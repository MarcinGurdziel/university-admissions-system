"""Zarządzanie lokalnym, przenośnym klastrem bazy danych PostgreSQL dla wersji desktopowej.

Odpowiada za automatyczne przygotowanie bazy danych w katalogu `runtime/` (bez instalatora
i uprawnień administratora), losowanie bezpiecznych haseł, uruchamianie i zatrzymywanie
PostgreSQL oraz rozdzielenie uprawnień między rolą właściciela (`pk_owner`, używaną tylko
do migracji) a rolą aplikacyjną (`pk_app`). Współpracuje z `start.py`, `backups.py` i `networking.py`.
"""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
HOME = Path(sys.executable).parent if getattr(sys, 'frozen', False) else ROOT
DATA = Path(os.environ.get('PK_DATA_DIR', HOME / 'runtime')).resolve()
# Biblioteki natywne PostgreSQL trzymamy poza katalogiem DLL PyInstallera.
# Jego biblioteki ICU mają takie same nazwy jak systemowe ICU Windows używane przez Qt, lecz inne ABI.
PG = HOME / 'vendor' / 'pgsql' / 'bin'
HIDDEN = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def _pg_env():
    """Buduje środowisko dla narzędzi PostgreSQL z wykluczeniem ścieżek DLL PySide6/Shiboken6."""
    env = os.environ.copy()
    if os.name == 'nt':
        parts = [p for p in env.get('PATH', '').split(os.pathsep)
                 if p and 'pyside6' not in p.lower() and 'shiboken6' not in p.lower()]
        env['PATH'] = os.pathsep.join([str(PG), *parts])
    return env


def command(args, **kwargs):
    """Uruchamia polecenie zewnętrzne PostgreSQL ze skorygowaną zmienną PATH i ukrytym oknem konsoli."""
    kwargs.setdefault('input', '')
    kwargs.setdefault('env', _pg_env())
    return subprocess.run([str(a) for a in args], check=True, capture_output=True,
                          encoding='utf-8', errors='replace', creationflags=HIDDEN, timeout=90, **kwargs)


def free_port(preferred, bind='127.0.0.1'):
    """Zwraca preferowany port TCP, jeśli jest wolny, albo losowy wolny port przydzielony przez system."""
    with socket.socket() as s:
        try:
            s.bind((bind, preferred))
        except OSError:
            s.bind((bind, 0))
        return s.getsockname()[1]


def report_bound_port(path, port):
    """Atomowo zapisuje numer faktycznie zajętego portu serwera do pliku tymczasowego dla launchera GUI."""
    if path is not None:
        pending = path.with_suffix('.tmp')
        pending.write_text(str(port), encoding='ascii')
        pending.replace(path)


def config():
    """Wczytuje lub inicjalizuje lokalną konfigurację runtime (port bazy i losowe sekrety)."""
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / 'local.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))
    value = {'db_port': free_port(55432), 'owner_password': secrets.token_urlsafe(32),
             'app_password': secrets.token_urlsafe(32), 'secret': secrets.token_urlsafe(64),
             'demo_password': secrets.token_urlsafe(12)}
    path.write_text(json.dumps(value, indent=2), encoding='utf-8')
    return value


def environment(owner=False):
    """Ustawia zmienne środowiskowe Django i PostgreSQL dla roli właściciela (pk_owner) lub aplikacji (pk_app)."""
    cfg = config()
    os.environ.update(PK_DATA_DIR=str(DATA), PK_SECRET_KEY=cfg['secret'],
                      PK_DB_PORT=str(cfg['db_port']), PK_DB_NAME=cfg.get('active_database', 'rekrutacja'),
                      PK_DOCUMENTS_PATH=cfg.get('documents_path', str(DATA / 'documents')),
                      PK_DB_USER='pk_owner' if owner else 'pk_app',
                      PK_DB_PASSWORD=cfg['owner_password'] if owner else cfg['app_password'],
                      DJANGO_SETTINGS_MODULE='server.settings')
    return cfg


def _running_pid_port(cluster, owner_password):
    """Sprawdza na podstawie postmaster.pid, czy klaster PostgreSQL już działa i akceptuje połączenia pk_owner."""
    pid_file = cluster / 'postmaster.pid'
    if not pid_file.is_file():
        return None
    try:
        lines = pid_file.read_text(encoding='utf-8', errors='replace').splitlines()
        port = int(lines[3].strip()) if len(lines) >= 4 else None
    except (OSError, ValueError):
        return None
    if not port:
        return None
    try:
        import psycopg
        with psycopg.connect(host='127.0.0.1', port=port, user='pk_owner',
                             password=owner_password, dbname='postgres', connect_timeout=2):
            return port
    except Exception:
        return None


def start_database():
    """Inicjalizuje klaster PostgreSQL (jeśli brak), uruchamia demona i zapewnia istnienie roli pk_app oraz bazy."""
    import psycopg
    from psycopg import sql
    cfg = config()
    if not (PG / 'pg_ctl.exe').exists():
        raise RuntimeError('Brak przenośnego PostgreSQL w vendor/pgsql. Uruchom przygotowanie pakietu.')
    cluster = DATA / 'postgres'
    if not (cluster / 'PG_VERSION').exists():
        pwfile = DATA / '.init-password'
        pwfile.write_text(cfg['owner_password'], encoding='utf-8')
        try:
            command([PG / 'initdb.exe', '-D', cluster, '-U', 'pk_owner', '--encoding=UTF8',
                     '--locale=C', '--auth=scram-sha-256', f'--pwfile={pwfile}'])
        finally:
            pwfile.unlink(missing_ok=True)
        with (cluster / 'postgresql.conf').open('a', encoding='utf-8') as f:
            f.write(f"\nlisten_addresses = '127.0.0.1'\nport = {cfg['db_port']}\nmax_connections = 40\nshared_buffers = '64MB'\n")
    live_port = _running_pid_port(cluster, cfg['owner_password'])
    if live_port:
        if live_port != cfg['db_port']:
            cfg['db_port'] = live_port
            (DATA / 'local.json').write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        status_running = True
    else:
        status = subprocess.run([str(PG / 'pg_ctl.exe'), '-D', str(cluster), 'status'],
                                capture_output=True, env=_pg_env(), creationflags=HIDDEN)
        status_running = status.returncode == 0
    if not status_running:
        # Jeśli zapamiętany port (np. 55432) został zajęty przez inny program, automatycznie wybierz wolny port.
        chosen_port = free_port(cfg['db_port'])
        if chosen_port != cfg['db_port']:
            cfg['db_port'] = chosen_port
            (DATA / 'local.json').write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        # Demon nie może dziedziczyć przechwyconego potoku (PIPE), bo communicate() czekałoby w nieskończoność na EOF.
        # Port dla tego startu musi obowiązywać również przy rozbieżnych ustawieniach istniejącego klastra.
        with (DATA / 'postgres-start.log').open('a', encoding='utf-8') as log:
            subprocess.run([str(PG / 'pg_ctl.exe'), '-D', str(cluster), '-l', str(DATA / 'postgres.log'),
                            '-o', f'-p {chosen_port}',
                            '-w', '-t', '45', 'start'], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                            env=_pg_env(), creationflags=HIDDEN, check=True, timeout=60)
    conn = psycopg.connect(host='127.0.0.1', port=cfg['db_port'], user='pk_owner',
                           password=cfg['owner_password'], dbname='postgres', autocommit=True, connect_timeout=5)
    with conn:
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='pk_app'").fetchone():
            conn.execute(sql.SQL('CREATE ROLE pk_app LOGIN PASSWORD {}').format(sql.Literal(cfg['app_password'])))
        else:
            conn.execute(sql.SQL('ALTER ROLE pk_app LOGIN PASSWORD {}').format(sql.Literal(cfg['app_password'])))
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname='rekrutacja'").fetchone():
            conn.execute('CREATE DATABASE rekrutacja OWNER pk_owner')
    return cfg


def stop_database():
    """Zatrzymuje lokalny klaster PostgreSQL w trybie fast."""
    if (DATA / 'postgres' / 'PG_VERSION').exists():
        command([PG / 'pg_ctl.exe', '-D', DATA / 'postgres', '-w', '-t', '30', '-m', 'fast', 'stop'])


def initialize():
    """Uruchamia bazę, wykonuje migracje i dane demonstracyjne jako pk_owner, a następnie nadaje ograniczone uprawnienia roli pk_app."""
    cfg = start_database()
    environment(owner=True)
    import django
    django.setup()
    from django.core.management import call_command
    from django.db import connection
    call_command('migrate', interactive=False, verbosity=0)
    # Zapis --password=wartość działa także dla hasła zaczynającego się od myślnika.
    call_command('seed_demo', f"--password={cfg['demo_password']}", verbosity=0)
    # Nadanie roli pk_app minimalnych niezbędnych uprawnień oraz zablokowanie modyfikacji tabel audytowych i publikacji.
    with connection.cursor() as cursor:
        from psycopg import sql
        cursor.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO pk_app').format(sql.Identifier(os.environ['PK_DB_NAME'])))
        cursor.execute('GRANT USAGE ON SCHEMA public TO pk_app;'
                       'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO pk_app;'
                       'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pk_app;'
                       'REVOKE UPDATE, DELETE, TRUNCATE ON admissions_auditevent, admissions_publication, admissions_rankingentry FROM pk_app;')
        # Surowe tabele audytu SQL należą do roli migracyjnej i są zapisywane wyłącznie przez wyzwalacze SECURITY DEFINER.
        cursor.execute("SELECT to_regclass('public.pk_row_audit')")
        if cursor.fetchone()[0]:
            cursor.execute('REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON pk_row_audit, pk_statement_audit, pk_offer_stats FROM pk_app;')
        # Zapisy danych kontaktowych przechodzą przez widok; jego wyzwalacz utrzymuje spójność opcjonalnych faktów 6NF.
        cursor.execute('REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON admissions_contactanchor, '
                       'admissions_candidatephone, admissions_candidateportfolio, '
                       'admissions_candidatenotificationaddress FROM pk_app;')
    connection.close()
    return cfg


def switch_to_app_role():
    """Obniża uprawnienia PostgreSQL z roli pk_owner do roli pk_app o najmniejszych uprawnieniach w tym samym procesie (ADR-05)."""
    cfg = environment(owner=False)
    from django.conf import settings
    from django.db import connections
    connections.close_all()
    for db_cfg in (settings.DATABASES['default'], connections.databases['default']):
        db_cfg['USER'] = 'pk_app'
        db_cfg['PASSWORD'] = cfg['app_password']
    for alias in list(connections):
        conn = connections[alias]
        conn.close()
        conn.settings_dict['USER'] = 'pk_app'
        conn.settings_dict['PASSWORD'] = cfg['app_password']
    return cfg
