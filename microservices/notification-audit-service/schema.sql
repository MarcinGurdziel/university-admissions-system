-- Niezależny schemat bazy danych dla pk-notification-audit (wzorzec Database per Service).
-- Fizycznie odseparowany od bazy PostgreSQL usługi admissions-core.

-- Tabela przetworzonych zdarzeń domenowych; klucz główny event_id zapewnia idempotentność zapisu.
CREATE TABLE IF NOT EXISTS processed_events (
    event_id VARCHAR(64) PRIMARY KEY,
    schema_version VARCHAR(16) NOT NULL,
    topic VARCHAR(120) NOT NULL,
    event_type VARCHAR(120) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'pk',
    entity VARCHAR(120) NOT NULL DEFAULT '',
    actor_id INTEGER NULL,
    actor_role VARCHAR(32) NOT NULL DEFAULT '',
    occurred_at VARCHAR(64) NOT NULL,
    processed_at VARCHAR(64) NOT NULL,
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_processed_events_topic_time
    ON processed_events (topic, processed_at DESC);

-- Rejestr dostarczeń powiadomień powiązany kaskadowo z tabelą przetworzonych zdarzeń.
CREATE TABLE IF NOT EXISTS delivery_log (
    id SERIAL PRIMARY KEY,
    event_id VARCHAR(64) NOT NULL REFERENCES processed_events(event_id) ON DELETE CASCADE,
    channel VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at VARCHAR(64) NOT NULL
);

-- Kolejka martwych komunikatów (Dead Letter Queue) dla uszkodzonych lub niepoprawnych zdarzeń Kafka.
CREATE TABLE IF NOT EXISTS dead_letter_events (
    id SERIAL PRIMARY KEY,
    topic VARCHAR(120) NOT NULL,
    raw_message TEXT NOT NULL,
    error TEXT NOT NULL,
    failed_at VARCHAR(64) NOT NULL
);
