"""Moduł tworzenia i odtwarzania spójnych kopii zapasowych systemu Rekrutacja PK.

Odpowiada za bezpieczne spakowanie całej bazy danych PostgreSQL, załączonych dokumentów
kandydatów, zdjęć oraz treści redakcyjnych do jednego archiwum ZIP opatrzonego sumami
kontrolnymi SHA-256. Współpracuje z modułem `portable.py` (ścieżki danych i konfiguracja)
oraz panelem administratora i poleceniem `--restore` w `start.py`, umożliwiając pewne
przywrócenie naboru bez ryzyka uszkodzenia aktualnej bazy.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile
import psycopg
from psycopg import sql
from portable import DATA, PG, HIDDEN, config


def _pg_tool(name):
    """Wyszukuje narzędzia pg_dump/pg_restore w pakiecie przenośnym Windows oraz obrazach Linux/Docker."""
    if os.name == 'nt':
        bundled = PG / f'{name}.exe'
        if bundled.is_file():
            return str(bundled)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f'Nie znaleziono narzędzia PostgreSQL: {name}')


def _run_pg(cmd, *, env, timeout):
    """Uruchamia narzędzie linii poleceń PostgreSQL z ukrytym oknem konsoli w systemie Windows."""
    kwargs = {'env': env, 'check': True, 'capture_output': True, 'timeout': timeout}
    if os.name == 'nt' and HIDDEN:
        kwargs['creationflags'] = HIDDEN
    return subprocess.run(cmd, **kwargs)


def make_backup():
    """Tworzy pełną, spójną kopię zapasową naboru w pliku ZIP.

    Blokuje na chwilę zapisy kampanii, zrzuca bazę danych PostgreSQL, dołącza dokumenty
    kandydatów i materiały redakcyjne, a następnie zapisuje plik manifest.json z sumami
    kontrolnymi SHA-256 do późniejszej weryfikacji integralności.
    """
    from django.conf import settings
    from django.db import transaction
    from admissions.models import Campaign, Application, Document, HousingApplication, ProfileDocument, Publication, ProfilePhoto
    with transaction.atomic():
        # Blokada wierszy kampanii zapewnia spójny obraz danych między zrzutem bazy a kopią plików.
        list(Campaign.objects.select_for_update().order_by('id'))
        dest = DATA / 'backups'
        dest.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        archive = dest / f'rekrutacja-{stamp}.zip'
        db = settings.DATABASES['default']
        db_host = db.get('HOST') or '127.0.0.1'
        db_port = str(db.get('PORT') or 5432)
        env = os.environ.copy()
        env['PGPASSWORD'] = db.get('PASSWORD') or ''
        demo_pw = (
            config().get('demo_password', '')
            if (DATA / 'local.json').is_file()
            else os.environ.get('PK_DEMO_PASSWORD', '')
        )
        with tempfile.TemporaryDirectory(prefix='pk-backup-', dir=DATA) as temp:
            dump = Path(temp) / 'database.dump'
            _run_pg([_pg_tool('pg_dump'), '-h', db_host, '-p', db_port,
                     '-U', db['USER'], '-d', db['NAME'], '-Fc', '--no-owner', '--no-acl', '-f', str(dump)],
                    env=env, timeout=120)
            files = {'database.dump': dump}
            editorial_file = DATA / 'editorial.json'
            if editorial_file.is_file():
                files['editorial.json'] = editorial_file
            editorial_media = DATA / 'editorial_media'
            if editorial_media.is_dir():
                for media_file in sorted(editorial_media.iterdir()):
                    if media_file.is_file() and re.fullmatch(r'[a-f0-9]{16}\.(jpg|png)', media_file.name):
                        files['editorial_media/' + media_file.name] = media_file
            for records in (Document.objects.all(), ProfilePhoto.objects.all(), ProfileDocument.objects.all()):
                for doc in records.iterator():
                    files['documents/' + doc.file.name.replace('\\', '/')] = Path(doc.file.path)
            # Budowanie spisu zawartości kopii: liczby kluczowych rekordów oraz odciski SHA-256 wszystkich plików.
            manifest = {'format': 1, 'created_at': stamp, 'postgres_major': '17',
                        'demo_password': demo_pw,
                        'counts': {'applications': Application.objects.count(), 'documents': Document.objects.count(),
                                   'publications': Publication.objects.count(), 'photos': ProfilePhoto.objects.count(),
                                   'profile_documents': ProfileDocument.objects.count(), 'housing': HousingApplication.objects.count()},
                        'files': {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}}
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                for name, path in files.items():
                    z.write(path, name)
                z.writestr('manifest.json', json.dumps(manifest, indent=2))
        return archive


def restore_backup(path, activate=True):
    """Sprawdza integralność archiwum kopii zapasowej i odtwarza ją do nowej, osobnej bazy PostgreSQL.

    Weryfikuje rozmiar manifestu, dozwolone ścieżki plików (ochrona przed atakiem Zip Slip)
    oraz sumy kontrolne SHA-256. Po załadowaniu danych porównuje liczbę rekordów z manifestem
    i — jeśli włączono `activate` — przełącza lokalną instalację na odtworzoną bazę.
    """
    cfg = config()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
    target = (DATA / 'restored' / stamp).resolve()
    target.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(path) as z:
        # Ograniczenie rozmiaru manifestu i weryfikacja wersji formatu przed rozpakowaniem jakichkolwiek danych.
        manifest_info = z.getinfo('manifest.json')
        if manifest_info.file_size > 10 * 1024 * 1024:
            raise ValueError('Plik manifest.json w kopii jest zbyt duży.')
        manifest = json.loads(z.read('manifest.json'))
        if manifest.get('format') != 1 or manifest.get('postgres_major') != '17':
            raise ValueError('Nieobsługiwany format kopii lub wersja PostgreSQL.')
        for name, checksum in manifest['files'].items():
            # Ochrona przed wydostaniem się plików poza katalog docelowy oraz sprawdzanie integralności SHA-256.
            file = (target / name).resolve()
            allowed_entry = (
                name in ('database.dump', 'editorial.json')
                or name.startswith('documents/')
                or bool(re.fullmatch(r'editorial_media/[a-f0-9]{16}\.(jpg|png)', name))
            )
            if not file.is_relative_to(target) or not allowed_entry:
                raise ValueError('Niepoprawna ścieżka w archiwum.')
            if z.getinfo(name).file_size > 2 * 1024**3:
                raise ValueError('Zbyt duży plik w kopii.')
            content = z.read(name)
            if hashlib.sha256(content).hexdigest() != checksum:
                raise ValueError('Suma kontrolna kopii nie zgadza się: ' + name)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
    # Odtwarzanie trafia zawsze do nowej, niezależnej bazy danych, aby nie nadpisać bieżących danych naboru.
    dbname = 'pk_restore_' + stamp
    db_host = os.environ.get('PK_DB_HOST', '127.0.0.1')
    credentials = dict(host=db_host, port=cfg['db_port'], user='pk_owner', password=cfg['owner_password'])
    with psycopg.connect(**credentials, dbname='postgres', autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {} OWNER pk_owner').format(sql.Identifier(dbname)))
    env = dict(os.environ, PGPASSWORD=cfg['owner_password'])
    _run_pg([_pg_tool('pg_restore'), '-h', db_host, '-p', str(cfg['db_port']),
             '-U', 'pk_owner', '-d', dbname, '--no-owner', '--no-acl', '--exit-on-error', str(target / 'database.dump')],
            env=env, timeout=180)
    with psycopg.connect(**credentials, dbname=dbname) as conn:
        tables = [('applications', 'application'), ('documents', 'document'), ('publications', 'publication')]
        if 'photos' in manifest['counts']:
            tables.append(('photos', 'profilephoto'))
        if 'profile_documents' in manifest['counts']:
            tables.append(('profile_documents','profiledocument'))
        if 'housing' in manifest['counts']:
            tables.append(('housing','housingapplication'))
        actual = {name: conn.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('admissions_' + table))).fetchone()[0]
                  for name, table in tables}
        if actual != manifest['counts']:
            raise ValueError('Liczba rekordów po odtworzeniu nie zgadza się z manifestem.')
        # Wysyłka e-mail mogła już zostać zrealizowana między wykonaniem kopii a jej odtworzeniem.
        if conn.execute("SELECT to_regclass('public.admissions_emaildelivery')").fetchone()[0]:
            conn.execute("UPDATE admissions_emaildelivery SET state='cancelled' WHERE state='pending'")
    # Atomowe przełączenie konfiguracji lokalnej i plików redakcyjnych (zapis do pliku .tmp i podmiana).
    if activate:
        cfg['active_database'] = dbname
        cfg['documents_path'] = str(target / 'documents')
        if manifest.get('demo_password'):
            cfg['demo_password'] = manifest['demo_password']
        restored_editorial = target / 'editorial.json'
        if restored_editorial.is_file():
            pending_ed = DATA / 'editorial.json.tmp'
            pending_ed.write_bytes(restored_editorial.read_bytes())
            pending_ed.replace(DATA / 'editorial.json')
        restored_media = target / 'editorial_media'
        if restored_media.is_dir():
            dest_media = DATA / 'editorial_media'
            dest_media.mkdir(parents=True, exist_ok=True)
            for media_file in restored_media.iterdir():
                if media_file.is_file() and re.fullmatch(r'[a-f0-9]{16}\.(jpg|png)', media_file.name):
                    tmp_media = dest_media / (media_file.name + '.tmp')
                    tmp_media.write_bytes(media_file.read_bytes())
                    tmp_media.replace(dest_media / media_file.name)
        pending = DATA / 'local.json.tmp'
        pending.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        pending.replace(DATA / 'local.json')
    return {'database': dbname, 'counts': actual, 'documents': str(target / 'documents'), 'activated': activate}
