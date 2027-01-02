"""Konsument kolejki zdarzeń Apache Kafka dla mikroserwisu `pk-notification-audit`.

Nasłuchuje w tle na wszystkie tematy rekrutacyjne (zgłoszenia, rankingi, akademiki, edycja
treści i audyt), przekazuje poprawne komunikaty do bazy w `storage.py`, a uszkodzone lub
niepoprawne wiadomości kieruje do kolejki błędów (DLQ), aby pojedynczy błąd nie zatrzymał
przetwarzania pozostałych zdarzeń.
"""
import json
import logging
import os
from threading import Event, Thread

log = logging.getLogger(__name__)

SUBSCRIBED_TOPICS = (
    'pk.admissions.applications',
    'pk.admissions.rankings',
    'pk.admissions.housing',
    'pk.admissions.editorial',
    'pk.admissions.audit',
)
DLQ_TOPIC = 'pk.admissions.dlq'


class KafkaAuditConsumer:
    """Konsument Apache Kafka w tle subskrybujący wszystkie tematy domenowe rekrutacji PK."""

    def __init__(self, store, *, bootstrap_servers=None, group_id='pk-notification-audit-v1', topics=SUBSCRIBED_TOPICS):
        self.store = store
        self.bootstrap = (bootstrap_servers if bootstrap_servers is not None
                          else os.environ.get('KAFKA_BOOTSTRAP_SERVERS', '')).strip()
        self.group_id = group_id
        self.topics = list(topics)
        self.connected = False
        self.last_error = ''
        self._stop = Event()
        self._thread = None

    def process_raw_message(self, topic, raw_bytes, *, dlq_producer=None):
        """Parsuje, waliduje i idempotentnie zapisuje pojedynczy komunikat Kafka; błędne ładunki kieruje do DLQ."""
        raw_text = raw_bytes.decode('utf-8', errors='replace') if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
        try:
            data = json.loads(raw_text)
            if isinstance(data, dict) and not data.get('topic'):
                data['topic'] = topic
            return self.store.ingest(data, channel='kafka-audit')
        except Exception as exc:
            self.store.record_dlq(topic, raw_text, str(exc))
            if dlq_producer is not None:
                try:
                    dlq_producer.send(DLQ_TOPIC, value=json.dumps({
                        'source_topic': topic, 'error': str(exc), 'raw': raw_text[:2000],
                    }, ensure_ascii=False).encode('utf-8'))
                except Exception:
                    pass
            return {'status': 'dlq', 'error': str(exc)}

    def start(self):
        """Uruchamia wątek demona konsumenta Kafka, jeśli skonfigurowano adresy brokerów."""
        if not self.bootstrap or self._thread is not None:
            return
        self._thread = Thread(target=self._run, daemon=True, name='pk-kafka-consumer')
        self._thread.start()

    def stop(self):
        """Sygnalizuje zatrzymanie pętli konsumenta i oczekuje na zakończenie wątku."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self):
        # Pętla z automatycznym ponawianiem połączenia po awarii brokera Kafka (co 5 sekund).
        while not self._stop.is_set():
            consumer = None
            dlq_producer = None
            try:
                from kafka import KafkaConsumer, KafkaProducer
                servers = [s.strip() for s in self.bootstrap.split(',') if s.strip()]
                consumer = KafkaConsumer(
                    *self.topics,
                    bootstrap_servers=servers,
                    group_id=self.group_id,
                    auto_offset_reset='earliest',
                    enable_auto_commit=True,
                    consumer_timeout_ms=1000,
                )
                dlq_producer = KafkaProducer(bootstrap_servers=servers)
                self.connected = True
                self.last_error = ''
                log.info('Connected to Apache Kafka (%s) on topics: %s', self.bootstrap, self.topics)
                while not self._stop.is_set():
                    records = consumer.poll(timeout_ms=1000)
                    for tp, messages in records.items():
                        for msg in messages:
                            self.process_raw_message(tp.topic, msg.value, dlq_producer=dlq_producer)
            except Exception as exc:
                self.connected = False
                self.last_error = f'{type(exc).__name__}: {exc}'
                log.warning('Kafka consumer retrying in 5s (%s).', self.last_error)
                self._stop.wait(5)
            finally:
                if consumer is not None:
                    try:
                        consumer.close()
                    except Exception:
                        pass
                if dlq_producer is not None:
                    try:
                        dlq_producer.close()
                    except Exception:
                        pass
