"""Serwis powiadomień i audytu (`pk-notification-audit`) — niezależny rejestr zdarzeń rekrutacyjnych.

Odpowiada za odbieranie zdarzeń z kolejki Apache Kafka (np. złożenie wniosku, publikacja
rankingu, wniosek o akademik), ich trwały i odporny na duplikaty zapis w osobnej bazie danych
oraz udostępnianie statystyk i ostatnich wpisów dla bramy `pk-api-gateway` pod `/events/*`.
Wszystkie wrażliwe punkty końcowe wymagają wewnętrznego tokenu bezpieczeństwa (`X-Internal-Token`).
"""
import hmac
from http import HTTPStatus
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

from consumer import KafkaAuditConsumer, SUBSCRIBED_TOPICS
from storage import EventStore

VERSION = (Path(__file__).resolve().parent / 'VERSION').read_text(encoding='utf-8').strip()


class NotificationAuditApp:
    """Mikroserwis WSGI (PEP 3333) obsługujący konsumpcję zdarzeń Kafka, idempotentny audyt i metryki."""

    def __init__(self, *, store=None, consumer=None, start_consumer=True, tenant_id=None, internal_token=None):
        self.tenant_id = (tenant_id or os.environ.get('PK_TENANT_ID', 'pk')).strip() or 'pk'
        self.internal_token = (internal_token if internal_token is not None
                               else os.environ.get('PK_INTERNAL_EVENT_TOKEN', '')).strip()
        self.store = store or EventStore()
        self.consumer = consumer or KafkaAuditConsumer(self.store)
        if start_consumer:
            self.consumer.start()

    def _has_internal_token(self, environ):
        """Porównuje nagłówek X-Internal-Token w czasie stałym (fail-closed Zero-Trust wewnątrz mesh-net)."""
        provided = (environ.get('HTTP_X_INTERNAL_TOKEN') or '').strip()
        return bool(self.internal_token) and bool(provided) and hmac.compare_digest(provided, self.internal_token)

    def _json(self, start_response, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        phrase = HTTPStatus(status_code).phrase
        start_response(f'{status_code} {phrase}', [
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Content-Length', str(len(body))),
            ('X-Service', f'pk-notification-audit/{VERSION}'),
            ('X-Content-Type-Options', 'nosniff'),
            ('Cache-Control', 'no-store'),
        ])
        return [body]

    def __call__(self, environ, start_response):
        method = environ.get('REQUEST_METHOD', 'GET').upper()
        path = environ.get('PATH_INFO', '/') or '/'
        query = {k: v[0] for k, v in parse_qs(environ.get('QUERY_STRING', '')).items()}

        # Punkt kontrolny zdrowia usługi (dostępny bez tokenu na potrzeby monitoringu kontenerów).
        if path == '/events/health':
            return self._json(start_response, 200, {
                'ready': True,
                'service': 'pk-notification-audit',
                'version': VERSION,
                'tenant_id': self.tenant_id,
                'db_backend': self.store.backend_name,
                'kafka_configured': bool(self.consumer.bootstrap),
                'kafka_connected': self.consumer.connected,
                'internal_auth_configured': bool(self.internal_token),
                'subscribed_topics': list(SUBSCRIBED_TOPICS),
            })

        # Zabezpieczony odczyt ostatnich zdarzeń (brama API zawęża zapytania kandydatów do ich własnego actor_id).
        if path == '/events/recent' and method == 'GET':
            if not self._has_internal_token(environ):
                return self._json(start_response, 403, {'detail': 'Brak autoryzacji wewnętrznej dla odczytu zdarzeń.'})
            limit = int(query.get('limit', '20')) if str(query.get('limit', '20')).isdigit() else 20
            topic = query.get('topic', '').strip()
            actor_raw = query.get('actor_id', '').strip()
            actor_id = int(actor_raw) if actor_raw.isdigit() else None
            return self._json(start_response, 200, {
                'service': 'pk-notification-audit',
                'events': self.store.recent_events(limit=limit, topic=topic, actor_id=actor_id),
            })

        if path == '/events/metrics' and method == 'GET':
            data = self.store.metrics()
            data.update({
                'service': 'pk-notification-audit',
                'version': VERSION,
                'db_backend': self.store.backend_name,
                'kafka_connected': self.consumer.connected,
            })
            return self._json(start_response, 200, data)

        if path == '/events/dlq' and method == 'GET':
            if not self._has_internal_token(environ):
                return self._json(start_response, 403, {'detail': 'Brak autoryzacji wewnętrznej dla odczytu DLQ.'})
            return self._json(start_response, 200, {
                'service': 'pk-notification-audit',
                'entries': self.store.dlq_entries(),
            })

        # Wewnętrzny mostek HTTP do bezpośredniego przyjmowania zdarzeń z głównego serwisu rekrutacji (fallback dla Kafki).
        if path == '/events/ingest' and method == 'POST':
            if not self._has_internal_token(environ):
                return self._json(start_response, 403, {'detail': 'Brak autoryzacji wewnętrznej kanału zdarzeń.'})
            try:
                length = int(environ.get('CONTENT_LENGTH') or 0)
            except ValueError:
                length = 0
            raw = environ['wsgi.input'].read(min(max(length, 0), 1024 * 1024))
            res = self.consumer.process_raw_message(query.get('topic', 'pk.admissions.audit'), raw)
            status = 400 if res.get('status') == 'dlq' else 200
            return self._json(start_response, status, res)

        return self._json(start_response, 404, {'detail': 'Nie znaleziono zasobu.'})


def create_app(**kwargs):
    """Fabryka instancji aplikacji WSGI dla mikroserwisu pk-notification-audit."""
    return NotificationAuditApp(**kwargs)
