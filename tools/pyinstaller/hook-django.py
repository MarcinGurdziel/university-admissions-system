"""Hook PyInstallera dołączający moduły i pliki Django potrzebne w przenośnej wersji aplikacji.

Podczas budowania pliku wykonywalnego `RekrutacjaPK.exe` przez `build_portable.py` PyInstaller
nie wykrywa automatycznie części dynamicznie ładowanych backendów, migracji oraz szablonów Django.
Ten plik jawnie wskazuje brakujące importy i zasoby z pakietów `django`, `admissions` oraz `web`.
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Jawna lista modułów ładowanych dynamicznie przez ustawienia Django, middleware oraz komendy zarządzające.
hiddenimports = [
    'django.contrib.auth.apps',
    'django.contrib.auth.backends',
    'django.contrib.contenttypes.apps',
    'django.contrib.staticfiles.apps',
    'django.core.cache.backends.locmem',
    'django.core.mail.backends.smtp',
    'django.core.mail.backends.locmem',
    'django.core.management.commands.check',
    'django.core.management.commands.migrate',
    'django.core.management.commands.test',
    'django.middleware.csrf',
    'django.middleware.security',
    'django.template.backends.django',
    'django.test.runner',
    'server.middleware',
    'whitenoise.middleware',
    'segno',
]
for package in ('django.db.backends.postgresql', 'django.contrib.auth.migrations',
                'django.contrib.contenttypes.migrations', 'django.template', 'django.templatetags'):
    hiddenimports.extend(collect_submodules(package))

# Mechanizmy ładowania komend zarządzających i migracji wykrywają pliki bezpośrednio na dysku.
datas = collect_data_files('django', include_py_files=True, includes=[
    'conf/locale/pl/**', 'contrib/auth/locale/pl/**',
    'contrib/auth/common-passwords.txt.gz', 'views/templates/**',
    'contrib/auth/migrations/*.py', 'contrib/contenttypes/migrations/*.py',
    'core/management/commands/check.py', 'core/management/commands/migrate.py',
    'core/management/commands/test.py',
])
datas += collect_data_files('admissions', include_py_files=True, includes=[
    'migrations/*.py', 'management/commands/seed_demo.py', 'tests.py', 'test_*.py',
])
datas += collect_data_files('web', includes=['templates/**', 'static/**'])
