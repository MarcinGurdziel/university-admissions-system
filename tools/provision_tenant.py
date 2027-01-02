"""Generator izolowanej konfiguracji kontenerowej Docker dla pojedynczej uczelni (tenanta).

Skrypt tworzy plik środowiskowy `.env.tenant-<id>` używany przez `docker-compose.tenant.yml`
w architekturze mikroserwisowej systemu Rekrutacja PK. Automatycznie losuje kryptograficznie
bezpieczne hasła baz, klucze podpisujące oraz identyfikator klastra Kafka, eliminując ręczne błędy.
"""
import argparse
import base64
from pathlib import Path
import re
import secrets
from uuid import uuid4


def generate_kafka_cluster_id():
    """Generuje poprawny 22-znakowy identyfikator klastra (URL-safe Base64) wymagany przez Kafka KRaft."""
    while True:
        cluster_id = base64.urlsafe_b64encode(uuid4().bytes).decode('ascii').rstrip('=')
        if not cluster_id.startswith('-'):
            return cluster_id


def main():
    """Odczytuje parametry z linii poleceń, generuje losowe sekrety i zapisuje gotowy plik `.env` tenanta."""
    parser = argparse.ArgumentParser(description='Generate isolated per-client Docker environment configuration.')
    parser.add_argument('--tenant', required=True, help='Short alphanumeric tenant identifier (e.g. pk, agh, pw).')
    parser.add_argument('--port', type=int, default=8082, help='External HTTP port for this client API Gateway.')
    parser.add_argument('--domain', default='', help='Optional public HTTPS domain for this client.')
    parser.add_argument('--demo', action='store_true', help='Enable demo dataset seeding on first boot.')
    parser.add_argument('--output', type=Path, help='Custom destination path for the generated env file.')
    args = parser.parse_args()

    # Ograniczenie nazwy tenanta do bezpiecznych znaków zapewnia poprawność nazw kontenerów i wolumenów Docker.
    tenant = args.tenant.strip().lower()
    if not re.fullmatch(r'[a-z][a-z0-9_]{1,23}', tenant):
        raise SystemExit('Tenant ID must be 2-24 chars: lowercase letters, digits or underscore, starting with a letter.')

    # Każde wdrożenie uczelniane otrzymuje własne, losowe klucze i hasła izolujące je od innych instancji.
    dest = args.output or (Path(__file__).resolve().parents[1] / f'.env.tenant-{tenant}')
    lines = [
        f'TENANT_ID={tenant}',
        f'TENANT_PORT={args.port}',
        f'TENANT_DOMAIN={args.domain}',
        f'KAFKA_CLUSTER_ID={generate_kafka_cluster_id()}',
        f'PK_SECRET_KEY={secrets.token_urlsafe(48)}',
        f'PK_INTERNAL_EVENT_TOKEN={secrets.token_urlsafe(36)}',
        f'ADMISSIONS_DB_PASSWORD={secrets.token_urlsafe(24)}',
        f'ADMISSIONS_APP_DB_PASSWORD={secrets.token_urlsafe(24)}',
        f'AUDIT_DB_PASSWORD={secrets.token_urlsafe(24)}',
        f'PK_SEED_DEMO={"1" if args.demo else "0"}',
        f'PK_DEMO_PASSWORD={secrets.token_urlsafe(12) if args.demo else ""}',
        'GATEWAY_RATE_LIMIT_PER_MIN=300',
        'ADMISSIONS_IMAGE_TAG=1.1.0',
        'CLIENT_IMAGE_TAG=1.0.0',
        'GATEWAY_IMAGE_TAG=1.0.0',
        'NOTIFICATION_IMAGE_TAG=1.0.0',
    ]
    dest.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'Generated isolated tenant config: {dest}')
    print('Launch dedicated containers with:')
    print(f'  docker compose -p pk-tenant-{tenant} --env-file {dest.name} -f docker-compose.tenant.yml up -d --build')


if __name__ == '__main__':
    main()
