#!/bin/sh
# Skrypt startowy kontenera pk-admissions-core (głównego serwisu rekrutacji Django).
# Przygotowuje bazę danych przed przyjęciem ruchu użytkowników, a następnie uruchamia serwer Gunicorn.
set -eu

# Krok 1: ustalenie adresu bazy używanego do migracji (preferowany adres właściciela schematu).
MIGRATE_DB_URL="${DATABASE_MIGRATION_URL:-${DATABASE_URL:-}}"
export MIGRATE_DB_URL

# Krok 2: aktywne oczekiwanie na gotowość serwera PostgreSQL (maksymalnie 30 sekund).
if [ -n "${MIGRATE_DB_URL}" ]; then
    echo "[pk-admissions-core] Waiting for PostgreSQL readiness..."
    python -c "
import os, sys, time, psycopg
url = os.environ['MIGRATE_DB_URL']
for attempt in range(30):
    try:
        with psycopg.connect(url, connect_timeout=3) as conn:
            conn.execute('SELECT 1')
        sys.exit(0)
    except Exception as exc:
        if attempt == 29:
            print(f'PostgreSQL not ready after 30s: {exc}', file=sys.stderr)
            sys.exit(1)
        time.sleep(1)
"
fi

# Krok 3: nałożenie migracji schematu, opcjonalne wgranie danych pokazowych oraz konfiguracja roli aplikacyjnej.
echo "[pk-admissions-core] Applying migrations..."
if [ -n "${DATABASE_MIGRATION_URL:-}" ]; then
    DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py migrate --noinput
    if [ "${PK_SEED_DEMO:-0}" = "1" ]; then
        echo "[pk-admissions-core] Ensuring idempotent demo seed..."
        DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py seed_demo --password="${PK_DEMO_PASSWORD:-DemoPass2027!}"
    fi
    if [ -n "${PK_APP_DB_PASSWORD:-}" ]; then
        echo "[pk-admissions-core] Configuring least-privilege PostgreSQL role (${PK_APP_DB_USER:-pk_app})..."
        DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py ensure_app_role
    fi
else
    python manage.py migrate --noinput
    if [ "${PK_SEED_DEMO:-0}" = "1" ]; then
        echo "[pk-admissions-core] Ensuring idempotent demo seed..."
        python manage.py seed_demo --password="${PK_DEMO_PASSWORD:-DemoPass2027!}"
    fi
fi

# Krok 4: usunięcie poświadczeń właściciela schematu (pk_owner) przed uruchomieniem Gunicorn jako pk_app (ADR-05).
unset DATABASE_MIGRATION_URL MIGRATE_DB_URL

# Krok 5: start produkcyjnego serwera WSGI Gunicorn obsługującego ruch HTTP serwisu rekrutacji.
echo "[pk-admissions-core] Starting Gunicorn on port ${PORT:-8000}..."
exec gunicorn server.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers "${GUNICORN_WORKERS:-1}" \
    --threads "${GUNICORN_THREADS:-8}" \
    --timeout "${GUNICORN_TIMEOUT:-120}" \
    --access-logfile -
