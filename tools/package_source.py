"""Eksport zatwierdzonych plików źródłowych, zasobów publicznych i dokumentacji do paczki wydaniowej.

Skrypt odpowiada w systemie Rekrutacja PK za przygotowanie czystego archiwum `RekrutacjaPK-zrodla.zip`
(oraz opcjonalnie katalogu publikacji na GitHub) w folderze `dist/<wersja>`. Stosuje ścisłą białą
listę zasobów oraz filtr katalogów prywatnych, aby do wydania nigdy nie trafiły lokalne bazy ani hasła.
"""
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Ścisła biała lista zasobów statycznych, plików głównych i dozwolonych rozszerzeń oraz lista wykluczeń prywatnych.
PUBLIC_ASSETS = (
    'pk.ico', 'pk.png', 'pk.webp', 'kampus-pk.jpg', 'makieta.jpg',
    'laboratorium.jpg', 'elektronika.jpg', 'energia.jpg', 'materialy.jpg',
    'most.jpg', 'pracownia-komputerowa.jpg', 'robotyka.jpg',
    'brands/facebook.png', 'brands/instagram.png', 'brands/spotify.png', 'brands/youtube.png',
    'krakow/bulwary.jpg', 'krakow/kazimierz.jpg', 'krakow/kopiec.jpg',
    'krakow/panorama.jpg', 'krakow/rynek.jpg', 'krakow/wawel.jpg',
    'krakow/zakrzowek.jpg', 'krakow/credits.json',
    'licenses/Python-LICENSE.txt', 'licenses/HTMX-LICENSE.txt', 'licenses/AlpineJS-LICENSE.txt',
    'maps/czyzyny-osm.json', 'maps/granice-natural-earth.json', 'maps/krakow-osm.json',
    'maps/region-natural-earth.json',
)
TOP_FILES = (
    '.gitignore', '.dockerignore', '.env.tenant.example', '.github/workflows/ci.yml',
    'docker-compose.yml', 'docker-compose.tenant.yml',
    'README.md', 'WYMAGANIA.md', 'THIRD-PARTY.md', 'requirements.txt',
    'requirements-lock.txt', 'start.py', 'portable.py', 'networking.py', 'backups.py',
    'manage.py', 'build_portable.py', 'Uruchom.bat',
)
SOURCE_TYPES = {
    'admissions': {'.py'}, 'desktop': {'.py'}, 'server': {'.py'}, 'tools': {'.py'},
    'web': {'.py', '.html', '.css', '.js'},
    'microservices': {'.py', '.txt', '.sql', '.mmd', '.sh'},
    'database': {'.py', '.md', '.sql', '.mmd', '.dbml', '.puml', '.json'},
    'architecture': {'.md', '.puml'},
}
EXTENSIONLESS_ALLOWED = {'Dockerfile', 'VERSION'}
PRIVATE_PARTS = {
    'private', 'raporty-prywatne', 'sources', 'validation', 'runtime', 'results',
    'tmp', 'backups', 'dist', 'build', '__pycache__',
}
PRIVATE_TOP_PARTS = {'vendor'}
PRIVATE_NAMES = {'readme-marcin.md', 'uzasadnienia-i-dowody.md', 'local.json'}


def public_assets():
    """Zwraca kolejne zweryfikowane pliki zasobów publicznych z katalogu `assets/`, blokując linki symboliczne."""
    for name in PUBLIC_ASSETS:
        source = ROOT / 'assets' / name
        if not source.is_file() or source.is_symlink() or source.resolve() != source:
            raise ValueError(f'Brak zatwierdzonego zasobu w projekcie: {name}')
        yield source


def public_files():
    """Wybiera wszystkie dozwolone pliki źródłowe i dokumentację projektu z wykluczeniem danych prywatnych.

    Sprawdza obecność wymaganych plików głównych oraz pomija linki symboliczne, katalogi robocze
    (`tmp`, `dist`, `backups`, `vendor`) i pliki konfiguracyjne z lokalnymi hasłami.
    """
    for name in TOP_FILES:
        source = ROOT / name
        if not source.is_file() or source.is_symlink() or source.resolve() != source:
            raise ValueError(f'Brak wymaganego pliku źródłowego w projekcie: {name}')
        yield source
    yield from public_assets()
    for folder, extensions in SOURCE_TYPES.items():
        for source in sorted((ROOT / folder).rglob('*')):
            rel_parts = tuple(part.lower() for part in source.relative_to(ROOT).parts)
            parts = set(rel_parts)
            allowed_name = source.suffix.lower() in extensions or (folder == 'microservices' and source.name in EXTENSIONLESS_ALLOWED)
            if (allowed_name and source.is_file()
                    and not source.is_symlink() and source.resolve() == source
                    and rel_parts[0] not in PRIVATE_TOP_PARTS
                    and not parts & PRIVATE_PARTS
                    and source.name.lower() not in PRIVATE_NAMES
                    and not any(part.startswith('.') for part in parts)):
                yield source


def main():
    """Pakuje zatwierdzone źródła do archiwum ZIP oraz opcjonalnie kopiuje je do katalogu `--github-dir`."""
    sys.path.insert(0, str(ROOT))
    from admissions.version import RELEASE

    dest = ROOT / 'dist' / RELEASE
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / 'RekrutacjaPK-zrodla.zip'
    github = dest / 'RekrutacjaPK-GitHub'
    export_directory = '--github-dir' in sys.argv
    if export_directory and github.exists():
        raise SystemExit(f'Katalog eksportu już istnieje: {github}. Wybierz nowy katalog wydania.')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for source in public_files():
            relative = source.relative_to(ROOT)
            bundle.write(source, Path('RekrutacjaPK-zrodla') / relative)
            if export_directory:
                target = github / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    print(archive)
    if export_directory:
        print(github)


if __name__ == '__main__':
    main()
