"""Eksport czystego schematu DDL bazy danych PostgreSQL do pliku `database/schema.sql`.

Skrypt korzysta z lokalnego narzędzia `pg_dump` (uruchamianego przez moduł `portable`) i zapisuje
wyłącznie definicje tabel, widoków, indeksów oraz wyzwalaczy systemu Rekrutacja PK — bez wierszy
kandydatów, haseł ani uprawnień ról, dzięki czemu wynik można bezpiecznie dołączać do repozytorium.
"""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from portable import DATA, PG, HIDDEN, config, start_database, stop_database

# Zapamiętanie stanu usługi PostgreSQL, aby zatrzymać ją po eksporcie tylko wtedy, gdy uruchomił ją ten skrypt.
cfg = config()
running = subprocess.run([str(PG / 'pg_ctl.exe'), '-D', str(DATA / 'postgres'), 'status'],
                         capture_output=True, creationflags=HIDDEN).returncode == 0
try:
    start_database()
    target = ROOT / 'database' / 'schema.sql'
    # Flagi --schema-only, --no-owner i --no-acl gwarantują czysty, przenośny zrzut samej struktury bazy.
    subprocess.run([str(PG / 'pg_dump.exe'), '-h', '127.0.0.1', '-p', str(cfg['db_port']),
                    '-U', 'pk_owner', '-d', cfg.get('active_database', 'rekrutacja'),
                    '--schema-only', '--no-owner', '--no-acl', '-f', str(target)],
                   env=dict(os.environ, PGPASSWORD=cfg['owner_password']),
                   capture_output=True, check=True, creationflags=HIDDEN, timeout=60)
    print('DDL bez danych:', target)
finally:
    if not running:
        stop_database()
