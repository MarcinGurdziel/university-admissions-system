#!/bin/sh
set -eu

MIGRATE_DB_URL="${DATABASE_MIGRATION_URL:-${DATABASE_URL:-}}"
export MIGRATE_DB_URL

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

echo "[pk-admissions-core] Applying migrations..."
if [ -n "${DATABASE_MIGRATION_URL:-}" ]; then
    DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py migrate --noinput
    if [ "${PK_SEED_DEMO:-0}" = "1" ]; then
        echo "[pk-admissions-core] Ensuring idempotent demo seed..."
        DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py seed_demo --password "${PK_DEMO_PASSWORD:-DemoPass2027!}"
    fi
    if [ -n "${PK_APP_DB_PASSWORD:-}" ]; then
        echo "[pk-admissions-core] Configuring least-privilege PostgreSQL role (${PK_APP_DB_USER:-pk_app})..."
        DATABASE_URL="${DATABASE_MIGRATION_URL}" python manage.py ensure_app_role
    fi
else
    python manage.py migrate --noinput
    if [ "${PK_SEED_DEMO:-0}" = "1" ]; then
        echo "[pk-admissions-core] Ensuring idempotent demo seed..."
        python manage.py seed_demo --password "${PK_DEMO_PASSWORD:-DemoPass2027!}"
    fi
fi

echo "[pk-admissions-core] Starting Gunicorn on port ${PORT:-8000}..."
exec gunicorn server.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers "${GUNICORN_WORKERS:-1}" \
    --threads "${GUNICORN_THREADS:-8}" \
    --timeout "${GUNICORN_TIMEOUT:-120}" \
    --access-logfile -
