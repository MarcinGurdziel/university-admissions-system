"""Warstwa zapisu zdarzeń i dziennika audytu dla mikroserwisu `pk-notification-audit`.

Zarządza osobną bazą danych tego mikroserwisu (PostgreSQL w Dockerze lub lekki SQLite
w testach lokalnych), dbając o to, aby każde zdarzenie z kolejki Kafka zostało zapisane
dokładnie raz (ochrona przed duplikatami po `event_id`) oraz aby błędne wiadomości trafiały
do osobnej tabeli kolejki błędów (DLQ). Współpracuje z `consumer.py` oraz `app.py`.
"""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
from threading import Lock

REQUIRED_FIELDS = ('event_id', 'event_type', 'topic', 'occurred_at')


def _parse_iso(ts):
    try:
        dt = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _compute_latency_ms(occurred_at, now_dt):
    dt = _parse_iso(occurred_at)
    if dt is None:
        return 0.0
    return round(max(0.0, (now_dt - dt).total_seconds() * 1000.0), 2)


class EventStore:
    """Wielowątkowe repozytorium z idempotentnym zapisem zdarzeń Kafka oraz obsługą kolejki DLQ."""

    def __init__(self, *, db_url=None, sqlite_path=None):
        self.db_url = (db_url if db_url is not None else os.environ.get('NOTIFICATION_DB_URL', '')).strip()
        self.is_postgres = self.db_url.startswith(('postgres://', 'postgresql://'))
        self.sqlite_path = sqlite_path or os.environ.get('NOTIFICATION_DB_PATH', ':memory:')
        self._lock = Lock()
        self._duplicates_skipped = 0
        self._conn = None
        if not self.is_postgres:
            if self.sqlite_path != ':memory:':
                Path(self.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.sqlite_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @property
    def backend_name(self):
        """Zwraca nazwę aktywnego silnika bazy danych ('postgresql' lub 'sqlite')."""
        return 'postgresql' if self.is_postgres else 'sqlite'

    def _pg_connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self.db_url, row_factory=dict_row, autocommit=True)

    def _init_schema(self):
        with self._lock:
            if self.is_postgres:
                ddl = (Path(__file__).resolve().parent / 'schema.sql').read_text(encoding='utf-8')
                with self._pg_connect() as conn:
                    conn.execute(ddl)
            else:
                self._conn.executescript("""
                    PRAGMA foreign_keys = ON;
                    CREATE TABLE IF NOT EXISTS processed_events (
                        event_id TEXT PRIMARY KEY,
                        schema_version TEXT NOT NULL,
                        topic TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        tenant_id TEXT NOT NULL DEFAULT 'pk',
                        entity TEXT NOT NULL DEFAULT '',
                        actor_id INTEGER NULL,
                        actor_role TEXT NOT NULL DEFAULT '',
                        occurred_at TEXT NOT NULL,
                        processed_at TEXT NOT NULL,
                        latency_ms REAL NOT NULL DEFAULT 0.0,
                        payload_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_processed_events_topic_time
                        ON processed_events (topic, processed_at DESC);
                    CREATE TABLE IF NOT EXISTS delivery_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL REFERENCES processed_events(event_id) ON DELETE CASCADE,
                        channel TEXT NOT NULL,
                        status TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS dead_letter_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        topic TEXT NOT NULL,
                        raw_message TEXT NOT NULL,
                        error TEXT NOT NULL,
                        failed_at TEXT NOT NULL
                    );
                """)
                self._conn.commit()

    def validate_envelope(self, envelope):
        """Sprawdza strukturę koperty zdarzenia, wymagane pola oraz format znacznika czasu ISO-8601."""
        if not isinstance(envelope, dict):
            raise ValueError('Zdarzenie musi być obiektem JSON.')
        for field in REQUIRED_FIELDS:
            if not str(envelope.get(field) or '').strip():
                raise ValueError(f'Brak wymaganego pola zdarzenia: {field}')
        if _parse_iso(envelope['occurred_at']) is None:
            raise ValueError('Niepoprawny znacznik czasu occurred_at (wymagany ISO-8601).')

    def record_dlq(self, topic, raw_message, error):
        """Zapisuje niepoprawny lub odrzucony komunikat Kafka w tabeli dead_letter_events (DLQ)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        raw_text = raw_message if isinstance(raw_message, str) else json.dumps(raw_message, ensure_ascii=False, default=str)
        with self._lock:
            if self.is_postgres:
                with self._pg_connect() as conn:
                    conn.execute(
                        'INSERT INTO dead_letter_events (topic, raw_message, error, failed_at) VALUES (%s, %s, %s, %s)',
                        (str(topic), raw_text[:4000], str(error)[:500], now_iso),
                    )
            else:
                self._conn.execute(
                    'INSERT INTO dead_letter_events (topic, raw_message, error, failed_at) VALUES (?, ?, ?, ?)',
                    (str(topic), raw_text[:4000], str(error)[:500], now_iso),
                )
                self._conn.commit()

    def ingest(self, envelope, *, channel='audit-mirror'):
        """Idempotentnie zapisuje zdarzenie domenowe (ON CONFLICT / INSERT OR IGNORE) i rejestruje wpis dostarczenia."""
        self.validate_envelope(envelope)
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        latency_ms = _compute_latency_ms(envelope['occurred_at'], now_dt)
        row = (
            str(envelope['event_id']).strip()[:64],
            str(envelope.get('schema_version') or '1.0')[:16],
            str(envelope['topic']).strip()[:120],
            str(envelope['event_type']).strip()[:120],
            str(envelope.get('tenant_id') or 'pk').strip()[:64],
            str(envelope.get('entity') or '')[:120],
            envelope.get('actor_id') if isinstance(envelope.get('actor_id'), int) else None,
            str(envelope.get('actor_role') or '')[:32],
            str(envelope['occurred_at'])[:64],
            now_iso,
            latency_ms,
            json.dumps(envelope.get('payload') if isinstance(envelope.get('payload'), dict) else {}, ensure_ascii=False, default=str),
        )
        with self._lock:
            if self.is_postgres:
                with self._pg_connect() as conn:
                    cur = conn.execute(
                        'INSERT INTO processed_events (event_id, schema_version, topic, event_type, tenant_id, '
                        'entity, actor_id, actor_role, occurred_at, processed_at, latency_ms, payload_json) '
                        'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (event_id) DO NOTHING RETURNING event_id',
                        row,
                    )
                    inserted = cur.fetchone() is not None
                    if not inserted:
                        self._duplicates_skipped += 1
                        return {'status': 'duplicate', 'event_id': row[0], 'latency_ms': latency_ms}
                    conn.execute(
                        'INSERT INTO delivery_log (event_id, channel, status, detail, created_at) VALUES (%s,%s,%s,%s,%s)',
                        (row[0], channel, 'dispatched', f"{row[3]} -> {row[5]}", now_iso),
                    )
            else:
                cur = self._conn.execute(
                    'INSERT OR IGNORE INTO processed_events (event_id, schema_version, topic, event_type, tenant_id, '
                    'entity, actor_id, actor_role, occurred_at, processed_at, latency_ms, payload_json) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    row,
                )
                if cur.rowcount == 0:
                    self._duplicates_skipped += 1
                    return {'status': 'duplicate', 'event_id': row[0], 'latency_ms': latency_ms}
                self._conn.execute(
                    'INSERT INTO delivery_log (event_id, channel, status, detail, created_at) VALUES (?,?,?,?,?)',
                    (row[0], channel, 'dispatched', f"{row[3]} -> {row[5]}", now_iso),
                )
                self._conn.commit()
        return {'status': 'processed', 'event_id': row[0], 'latency_ms': latency_ms}

    def recent_events(self, *, limit=20, topic='', actor_id=None):
        """Pobiera ostatnie zapisane zdarzenia audytowe z opcjonalnym filtrowaniem po temacie i użytkowniku."""
        lim = max(1, min(int(limit), 100))
        clauses = []
        params = []
        placeholder = '%s' if self.is_postgres else '?'
        if topic:
            clauses.append(f'topic={placeholder}')
            params.append(topic)
        if actor_id is not None:
            # Kandydat widzi swoje własne zdarzenia oraz publiczne zdarzenia publikacji list rankingowych.
            clauses.append(
                f"(actor_id={placeholder} OR (topic='pk.admissions.rankings' "
                f"AND (event_type LIKE {placeholder} OR event_type LIKE {placeholder})))"
            )
            params.extend((int(actor_id), 'publication.%', 'ranking.%'))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        params.append(lim)
        query_sql = f'SELECT * FROM processed_events{where} ORDER BY processed_at DESC LIMIT {placeholder}'
        with self._lock:
            if self.is_postgres:
                with self._pg_connect() as conn:
                    rows = conn.execute(query_sql, tuple(params)).fetchall()
            else:
                rows = [dict(r) for r in self._conn.execute(query_sql, tuple(params)).fetchall()]
        for item in rows:
            try:
                item['payload'] = json.loads(item.pop('payload_json', '{}'))
            except ValueError:
                item['payload'] = {}
        return rows

    def dlq_entries(self, limit=25):
        """Zwraca ostatnie odrzucone komunikaty zapisane w kolejce błędów (Dead Letter Queue)."""
        lim = max(1, min(int(limit), 100))
        with self._lock:
            if self.is_postgres:
                with self._pg_connect() as conn:
                    return conn.execute('SELECT * FROM dead_letter_events ORDER BY id DESC LIMIT %s', (lim,)).fetchall()
            return [dict(r) for r in self._conn.execute(
                'SELECT * FROM dead_letter_events ORDER BY id DESC LIMIT ?', (lim,)
            ).fetchall()]

    def metrics(self):
        """Zwraca zagregowane statystyki przetworzonych zdarzeń, duplikatów, DLQ oraz opóźnień (średnia, P95)."""
        with self._lock:
            if self.is_postgres:
                with self._pg_connect() as conn:
                    total = conn.execute('SELECT count(*) AS c FROM processed_events').fetchone()['c']
                    dlq = conn.execute('SELECT count(*) AS c FROM dead_letter_events').fetchone()['c']
                    deliveries = conn.execute('SELECT count(*) AS c FROM delivery_log').fetchone()['c']
                    by_topic = {
                        r['topic']: r['c']
                        for r in conn.execute('SELECT topic, count(*) AS c FROM processed_events GROUP BY topic').fetchall()
                    }
                    latencies = [
                        float(r['latency_ms'])
                        for r in conn.execute('SELECT latency_ms FROM processed_events ORDER BY processed_at DESC LIMIT 500').fetchall()
                    ]
            else:
                total = self._conn.execute('SELECT count(*) FROM processed_events').fetchone()[0]
                dlq = self._conn.execute('SELECT count(*) FROM dead_letter_events').fetchone()[0]
                deliveries = self._conn.execute('SELECT count(*) FROM delivery_log').fetchone()[0]
                by_topic = {
                    r[0]: r[1]
                    for r in self._conn.execute('SELECT topic, count(*) FROM processed_events GROUP BY topic').fetchall()
                }
                latencies = [
                    float(r[0])
                    for r in self._conn.execute('SELECT latency_ms FROM processed_events ORDER BY processed_at DESC LIMIT 500').fetchall()
                ]
            latencies.sort()
            n = len(latencies)
            p95 = latencies[max(0, math.ceil(0.95 * n) - 1)] if n else 0.0
            avg = (sum(latencies) / n) if n else 0.0
            return {
                'processed_total': total,
                'deliveries_total': deliveries,
                'duplicates_skipped': self._duplicates_skipped,
                'dlq_total': dlq,
                'avg_latency_ms': round(avg, 2),
                'p95_latency_ms': round(p95, 2),
                'by_topic': by_topic,
            }
