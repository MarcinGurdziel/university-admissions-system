"""Buduje przenośny pakiet Windows x64 zawierający Pythona, Qt (PySide6) oraz bazę PostgreSQL."""
from importlib.util import find_spec
from pathlib import Path
import os
import shutil
import subprocess
import sys
import zipfile
from admissions.version import RELEASE
from tools.package_source import public_assets, public_files

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
release = ROOT / 'dist' / RELEASE
build = ROOT / 'build' / RELEASE
release.mkdir(parents=True, exist_ok=True)
dest = release / 'RekrutacjaPK'
package_only = '--package-only' in sys.argv
if package_only and not (dest / 'RekrutacjaPK.exe').exists():
    raise SystemExit('Brak zbudowanej aplikacji. Najpierw uruchom pełne budowanie.')
if not package_only and (dest / 'runtime').exists():
    raise SystemExit(f'Katalog {dest} zawiera dane użytkownika. Zachowaj jego runtime poza katalogiem budowania przed przebudową.')
if not (ROOT / 'vendor/pgsql/bin/postgres.exe').exists():
    raise SystemExit('Najpierw przygotuj vendor/pgsql zgodnie z README.')
if not package_only:
    missing = [module for module in ('PyInstaller', 'segno', 'whitenoise') if find_spec(module) is None]
    if missing:
        raise SystemExit(
            f'Brak wymaganych modułów do zbudowania pakietu ({", ".join(missing)}). '
            'Zainstaluj requirements-lock.txt w interpreterze używanym do budowania.'
        )
env = dict(os.environ, DJANGO_SETTINGS_MODULE='server.settings')
# Narzędzia budowania mogą wstrzykiwać do PATH obce biblioteki natywne (np. Poppler).
# Zależność ICU dla Qt musi wskazywać systemowe DLL Windows, a nie niekompatybilną wersję z innej aplikacji.
windows = Path(os.environ.get('SystemRoot', 'C:/Windows'))
env['PATH'] = os.pathsep.join(str(p) for p in [Path(sys.executable).parent, Path(sys.base_prefix), windows/'System32', windows])
command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
           '--distpath', str(release), '--workpath', str(build / 'work'), '--specpath', str(build),
           '--name', 'RekrutacjaPK', '--icon', str(ROOT / 'assets' / 'pk.ico'),
           '--hidden-import', 'server.settings', '--hidden-import', 'server.urls',
           '--hidden-import', 'server.middleware',
           '--additional-hooks-dir', str(ROOT / 'tools' / 'pyinstaller'),
           '--collect-submodules', 'admissions', '--collect-submodules', 'web',
           '--collect-submodules', 'rest_framework', '--collect-submodules', 'database',
           '--add-data', f"{ROOT / 'web' / 'templates'};web/templates",
           '--add-data', f"{ROOT / 'web' / 'static'};web/static",
           '--exclude-module', 'PySide6.QtWebEngineCore', '--exclude-module', 'PySide6.QtWebEngineWidgets',
           '--exclude-module', 'tkinter']
for source in public_assets():
    command.extend(['--add-data', f'{source};{source.parent.relative_to(ROOT)}'])
command.append(str(ROOT / 'start.py'))
if not package_only:
    subprocess.run(command, check=True, env=env)
if not package_only:
    shutil.copytree(ROOT / 'vendor/pgsql', dest / 'vendor/pgsql', dirs_exist_ok=True)
elif not (dest / 'vendor/pgsql/bin/postgres.exe').exists():
    raise SystemExit('Niekompletny pakiet: brak PostgreSQL. Uruchom pełne budowanie.')
cloudflared = ROOT / 'vendor/cloudflared/cloudflared.exe'
if cloudflared.is_file():
    tunnel_dir = dest / 'vendor/cloudflared'
    tunnel_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cloudflared, tunnel_dir / cloudflared.name)
for filename in ['README.md', 'WYMAGANIA.md', 'THIRD-PARTY.md', 'Uruchom.bat']:
    shutil.copy2(ROOT / filename, dest / filename)
for source in public_files():
    relative = source.relative_to(ROOT)
    if relative.parts[0] in {'architecture', 'database'}:
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
# Windows dostarcza ABI ICU wymagane przez tę kompilację Qt; obcy plik icuuc.dll w _internal
# przysłania go i powoduje błąd brakującej procedury przed otwarciem okna aplikacji.
if (dest / '_internal/icuuc.dll').exists():
    raise RuntimeError('Nieprawidłowa biblioteka ICU w pakiecie. Sprawdź PATH środowiska budowania.')
# Zbieranie plików licencji zainstalowanych pakietów Pythona oraz pakowanie dystrybucyjnego ZIP.
licenses = dest / 'licenses'
licenses.mkdir(exist_ok=True)
import importlib.metadata
for distribution in importlib.metadata.distributions():
    for file in distribution.files or []:
        if any(word in str(file).lower() for word in ['/licenses/', '/license', '/copying']):
            source = distribution.locate_file(file)
            if source.is_file():
                target = licenses / distribution.metadata['Name'] / file.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
archive = release / 'RekrutacjaPK-Windows-x64.zip'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for file in dest.rglob('*'):
        if (file.is_file() and not {'runtime', 'results'} & set(file.relative_to(dest).parts)
                and file.name not in {'README-Marcin.md', 'UZASADNIENIA-I-DOWODY.md'}):
            z.write(file, file.relative_to(dest.parent))
print('Pakiet przenośny:', archive)
