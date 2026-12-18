"""Konfiguracja roli PostgreSQL o najmniejszych uprawnieniach (`pk_app`) dla wdrożeń Docker/serwerowych.

Odzwierciedla politykę uprawnień GRANT/REVOKE z `portable.py` (ADR-05 / N03):
- `pk_owner` wykonuje migracje i jest właścicielem obiektów schematu;
- `pk_app` łączy się w czasie działania z odebranym prawem modyfikacji logów audytu,
  niezmiennych publikacji/rankingów, tabel wyzwalaczy SQL oraz tabel faktów kontaktowych 6NF.
"""
import os
from django.core.management.base import BaseCommand
from django.db import connection
from psycopg import sql


class Command(BaseCommand):
    help = 'Create/update least-privilege runtime DB role (pk_app) and apply ADR-05 grants.'

    def handle(self, *args, **options):
        """Tworzy lub aktualizuje rolę uruchomieniową i nakłada ograniczenia uprawnień zgodnie z ADR-05."""
        role = os.environ.get('PK_APP_DB_USER', 'pk_app').strip() or 'pk_app'
        password = os.environ.get('PK_APP_DB_PASSWORD', '').strip()
        if not password:
            self.stdout.write('PK_APP_DB_PASSWORD not set; skipping least-privilege role setup.')
            return

        dbname = connection.settings_dict['NAME']
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [role])
            if cursor.fetchone():
                cursor.execute(sql.SQL('ALTER ROLE {} LOGIN PASSWORD {}').format(
                    sql.Identifier(role), sql.Literal(password),
                ))
            else:
                cursor.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(
                    sql.Identifier(role), sql.Literal(password),
                ))
            cursor.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(
                sql.Identifier(dbname), sql.Identifier(role),
            ))
            cursor.execute(sql.SQL(
                'GRANT USAGE ON SCHEMA public TO {r};'
                'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {r};'
                'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {r};'
                'REVOKE UPDATE, DELETE, TRUNCATE ON admissions_auditevent, admissions_publication, admissions_rankingentry FROM {r};'
            ).format(r=sql.Identifier(role)))
            cursor.execute("SELECT to_regclass('public.pk_row_audit')")
            if cursor.fetchone()[0]:
                cursor.execute(sql.SQL(
                    'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON pk_row_audit, pk_statement_audit, pk_offer_stats FROM {r};'
                ).format(r=sql.Identifier(role)))
            cursor.execute("SELECT to_regclass('public.admissions_contactanchor')")
            if cursor.fetchone()[0]:
                cursor.execute(sql.SQL(
                    'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON admissions_contactanchor, '
                    'admissions_candidatephone, admissions_candidateportfolio, '
                    'admissions_candidatenotificationaddress FROM {r};'
                ).format(r=sql.Identifier(role)))
        self.stdout.write(f'Applied ADR-05 least-privilege grants for PostgreSQL role "{role}".')
