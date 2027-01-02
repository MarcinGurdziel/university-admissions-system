"""Bezpieczny transakcyjnie wydawca zdarzeń rekrutacyjnych do szyny Apache Kafka lub mostka HTTP.

Plik odpowiada za przekazywanie ważnych zdarzeń z systemu Rekrutacja PK (np. złożenie zgłoszenia,
publikacja rankingu, przydział akademika) do zewnętrznych usług analitycznych i raportowych.
Zdarzenia wysyłane są dopiero po trwałym zapisaniu zmian w PostgreSQL (`on_commit`), przed wysyłką
automatycznie wycinane są wrażliwe dane osobowe (Privacy by Design), a w lokalnym trybie offline
moduł działa bez obciążania systemu.
"""
from datetime import datetime, timezone
import json
import logging
import os
from threading import Lock
from uuid import uuid4

from django.conf import settings
from django.db import transaction

log = logging.getLogger(__name__)

SCHEMA_VERSION = '1.0'

# Reguły trasowania zdarzeń: prefiks akcji audytowej decyduje o docelowym temacie (topic) w Apache Kafka.
TOPIC_ROUTES = (
    (('application.', 'oath.', 'enrollment.', 'document.'), 'pk.admissions.applications'),
    (('publication.', 'ranking.', 'campaign.', 'offer.'), 'pk.admissions.rankings'),
    (('housing.', 'dormitory.'), 'pk.admissions.housing'),
    (('editorial.', 'program.'), 'pk.admissions.editorial'),
)
DEFAULT_TOPIC = 'pk.admissions.audit'
# Pola PII i wolne komentarze wycinane z koperty Kafka (Privacy by Design, ZBD §13.6);
# pełne `details` (w tym `reason` wymagane przez F18/F22) pozostają wyłącznie w `admissions_auditevent`.
_PII_PAYLOAD_KEYS = frozenset({
    'email', 'reason', 'feedback', 'student_number', 'pesel', 'phone',
    'address', 'first_name', 'last_name', 'password', 'body', 'message', 'note',
})

_LOCK = Lock()
_PRODUCER = None
_PRODUCER_BACKEND = None
_TEST_SINK = None


def _sanitize_payload(value):
    """Rekurencyjnie usuwa z ładunku Kafka pola mogące zawierać dane osobowe lub wolny tekst."""
    if isinstance(value, dict):
        return {
            key: _sanitize_payload(item)
            for key, item in value.items()
            if str(key).strip().lower() not in _PII_PAYLOAD_KEYS
        }
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    return value


def topic_for_action(action):
    """Mapuje prefiks nazwy akcji audytowej na docelowy temat (topic) w Apache Kafka."""
    text = str(action or '').strip().lower()
    for prefixes, topic in TOPIC_ROUTES:
        if text.startswith(prefixes):
            return topic
    return DEFAULT_TOPIC


def build_envelope(*, action, entity, actor_id=None, actor_role='', details=None, audit_id=None):
    """Tworzy wersjonowaną kopertę JSON zdarzenia z kluczem partycjonowania `tenant:entity`."""
    topic = topic_for_action(action)
    tenant = getattr(settings, 'PK_TENANT_ID', '') or os.environ.get('PK_TENANT_ID', 'pk')
    return {
        'event_id': str(uuid4()),
        'schema_version': SCHEMA_VERSION,
        'topic': topic,
        'event_type': str(action),
        'occurred_at': datetime.now(timezone.utc).isoformat(),
        'source_service': 'pk-admissions-core',
        'tenant_id': tenant,
        'partition_key': f'{tenant}:{entity}',
        'entity': str(entity),
        'actor_id': actor_id,
        'actor_role': str(actor_role or ''),
        'audit_id': audit_id,
        'payload': _sanitize_payload(details) if isinstance(details, dict) else {},
    }


def set_test_sink(callback):
    """Podpina wywołanie zwrotne w pamięci `callback(envelope)` na potrzeby deterministycznych testów."""
    global _TEST_SINK
    _TEST_SINK = callback


def _bootstrap_servers():
    return str(getattr(settings, 'PK_KAFKA_BOOTSTRAP', '') or os.environ.get('PK_KAFKA_BOOTSTRAP', '')).strip()


def _http_bridge_url():
    return str(getattr(settings, 'PK_EVENT_HTTP_BRIDGE', '') or os.environ.get('PK_EVENT_HTTP_BRIDGE', '')).strip()


def _get_producer(bootstrap):
    """Leniwie inicjalizuje pojedynczą instancję producenta Kafka (preferując `confluent-kafka`)."""
    global _PRODUCER, _PRODUCER_BACKEND
    with _LOCK:
        if _PRODUCER is not None:
            return _PRODUCER, _PRODUCER_BACKEND
        try:
            from confluent_kafka import Producer as ConfluentProducer
            _PRODUCER = ConfluentProducer({
                'bootstrap.servers': bootstrap,
                'client.id': 'pk-admissions-core',
                'acks': 'all',
                'retries': 3,
                'linger.ms': 5,
            })
            _PRODUCER_BACKEND = 'confluent'
            return _PRODUCER, _PRODUCER_BACKEND
        except ImportError:
            pass
        try:
            from kafka import KafkaProducer
            servers = [s.strip() for s in bootstrap.split(',') if s.strip()]
            _PRODUCER = KafkaProducer(
                bootstrap_servers=servers,
                client_id='pk-admissions-core',
                acks='all',
                retries=3,
                request_timeout_ms=5000,
                max_block_ms=5000,
                key_serializer=lambda k: str(k).encode('utf-8'),
                value_serializer=lambda v: json.dumps(v, ensure_ascii=False, default=str).encode('utf-8'),
            )
            _PRODUCER_BACKEND = 'kafka-python'
            return _PRODUCER, _PRODUCER_BACKEND
        except Exception as exc:
            log.warning('Apache Kafka producer unavailable (%s); continuing without broker.', exc)
            return None, None


def publish_envelope(envelope):
    """Dostarcza pojedynczą kopertę zdarzenia do odbiornika testowego, brokera Kafka lub mostka HTTP."""
    # Odbiornik testowy ma pierwszeństwo, aby testy jednostkowe mogły deterministycznie sprawdzać emisję bez brokera.
    if _TEST_SINK is not None:
        _TEST_SINK(envelope)
        return True

    bootstrap = _bootstrap_servers()
    if bootstrap:
        producer, backend = _get_producer(bootstrap)
        if producer is not None:
            try:
                topic = envelope['topic']
                key = envelope['partition_key']
                if backend == 'confluent':
                    body = json.dumps(envelope, ensure_ascii=False, default=str).encode('utf-8')
                    producer.produce(topic, key=key.encode('utf-8'), value=body)
                    producer.poll(0)
                else:
                    producer.send(topic, key=key, value=envelope)
                return True
            except Exception as exc:
                # Awaria zewnętrznego brokera nie przerywa pracy głównej aplikacji rekrutacyjnej.
                log.warning('Kafka publish failed for %s (%s).', envelope.get('event_type'), exc)

    bridge = _http_bridge_url()
    if bridge:
        try:
            import requests
            headers = {'Content-Type': 'application/json'}
            token = os.environ.get('PK_INTERNAL_EVENT_TOKEN', '').strip()
            if token:
                headers['X-Internal-Token'] = token
            requests.post(bridge, json=envelope, headers=headers, timeout=3)
            return True
        except Exception as exc:
            log.warning('Event HTTP bridge delivery failed (%s).', exc)
    return False


def schedule_domain_event(*, action, entity, actor_id=None, actor_role='', details=None, audit_id=None):
    """Planuje publikację zdarzenia po zatwierdzeniu transakcji (nie wykonuje pracy, gdy żaden kanał nie jest aktywny)."""
    if _TEST_SINK is None and not _bootstrap_servers() and not _http_bridge_url():
        return None
    envelope = build_envelope(
        action=action, entity=entity, actor_id=actor_id,
        actor_role=actor_role, details=details, audit_id=audit_id,
    )
    # `on_commit` gwarantuje, że wycofana transakcja bazy danych nigdy nie wyśle fałszywego zdarzenia do Kafki.
    transaction.on_commit(lambda env=envelope: publish_envelope(env))
    return envelope
