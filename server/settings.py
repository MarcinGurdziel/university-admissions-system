"""Główny plik konfiguracji Django dla systemu Rekrutacja PK (wersja desktopowa, webowa i Docker).

Definiuje połączenie z bazą PostgreSQL, listę zainstalowanych aplikacji (`admissions`, `web`),
warstwy bezpieczeństwa (middleware, CSRF, dozwolone hosty), obsługę plików statycznych,
wysyłkę poczty SMTP, limity zapytań REST API oraz wymagania dotyczące siły haseł.
Używany przez `manage.py`, `server/wsgi.py`, `start.py` oraz kontener `pk-admissions-core`.
"""
from importlib.util import find_spec
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

# Ścieżki bazowe oraz flagi trybu chmurowego, zaufanego proxy i integracji zdarzeniowej
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('PK_DATA_DIR', BASE_DIR / 'runtime'))
DATA_DIR.mkdir(parents=True, exist_ok=True)
PK_CLOUD = os.environ.get('PK_CLOUD', '').strip().lower() in ('1', 'true', 'yes')
PK_TRUST_PROXY = os.environ.get('PK_TRUST_PROXY', '').strip().lower() in ('1', 'true', 'yes') or PK_CLOUD
PK_TENANT_ID = os.environ.get('PK_TENANT_ID', 'pk').strip() or 'pk'
PK_KAFKA_BOOTSTRAP = os.environ.get('PK_KAFKA_BOOTSTRAP', '').strip()
PK_EVENT_HTTP_BRIDGE = os.environ.get('PK_EVENT_HTTP_BRIDGE', '').strip()

# Klucz kryptograficzny Django: w trybie chmurowym (PK_CLOUD=1) musi zostać jawnie dostarczony ze środowiska.
SECRET_KEY = os.environ.get('PK_SECRET_KEY', '').strip()
if not SECRET_KEY:
    if PK_CLOUD:
        raise RuntimeError('PK_SECRET_KEY environment variable is required when PK_CLOUD=1.')
    SECRET_KEY = 'development-only-run-through-launcher'
DEBUG = False

# Dozwolone hosty oraz zaufane pochodzenia dla ochrony CSRF (w tym tunele i brama API)
_extra_hosts = [h.strip() for h in os.environ.get('PK_SERVER_HOSTS', '').split(',') if h.strip()]
_public_host = os.environ.get('PK_PUBLIC_HOST', '').strip()
ALLOWED_HOSTS = list(dict.fromkeys([
    '127.0.0.1', 'localhost', 'testserver',
    'admissions-core', 'pk-admissions-core', 'api-gateway', 'pk-api-gateway',
    '.trycloudflare.com', '.ts.net', '.local',
    *_extra_hosts,
    *([_public_host] if _public_host else []),
]))

_server_port = os.environ.get('PK_SERVER_PORT', '').strip()
_gateway_port = (os.environ.get('GATEWAY_PORT') or os.environ.get('TENANT_PORT') or '8080').strip()
_extra_origins = [o.strip() for o in os.environ.get('PK_CSRF_ORIGINS', '').split(',') if o.strip()]
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([
    'https://*.trycloudflare.com',
    'https://*.ts.net',
    'http://127.0.0.1',
    'http://localhost',
    f'http://127.0.0.1:{_gateway_port}',
    f'http://localhost:{_gateway_port}',
    'https://127.0.0.1',
    'https://localhost',
    *_extra_origins,
]))
for _host in _extra_hosts:
    CSRF_TRUSTED_ORIGINS.append(f'https://{_host}')
    if _server_port:
        CSRF_TRUSTED_ORIGINS.append(f'https://{_host}:{_server_port}')
if _public_host:
    CSRF_TRUSTED_ORIGINS.append(f'https://{_public_host}')

# Nagłówki bezpieczeństwa proxy oraz konfiguracja ciasteczka CSRF
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = False  # Wymagane, aby HTMX mógł odczytać token CSRF do nagłówka X-CSRFToken.

# Uwaga: NIE dodawać tutaj django.contrib.sessions; sesje webowe współdzielą admissions.models.Session,
# dzięki czemu schemat PostgreSQL oraz model referencyjny 6NF (N02/N10) pozostają bez zmian.
INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.staticfiles',
    'rest_framework',
    'admissions',
    'web',
]

MIDDLEWARE = [
    'server.middleware.LocalProxyMiddleware',
    'server.middleware.SecurityHeadersMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    *(['whitenoise.middleware.WhiteNoiseMiddleware'] if find_spec('whitenoise') and (PK_CLOUD or (BASE_DIR / 'staticfiles').is_dir()) else []),
    'django.middleware.csrf.CsrfViewMiddleware',
]

# Konfiguracja szablonów HTML oraz serwowania plików statycznych (CSS/JS) przez WhiteNoise w trybie kontenerowym.
ROOT_URLCONF = 'server.urls'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [],
    'APP_DIRS': True,
    'OPTIONS': {
        'context_processors': [
            'django.template.context_processors.request',
            'django.template.context_processors.static',
            'web.context_processors.portal',
        ],
    },
}]
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': (
            'whitenoise.storage.CompressedStaticFilesStorage'
            if find_spec('whitenoise')
            else 'django.contrib.staticfiles.storage.StaticFilesStorage'
        ),
    },
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
AUTH_USER_MODEL = 'admissions.User'


def _database_config():
    """Buduje konfigurację połączenia z PostgreSQL na podstawie DATABASE_URL lub zmiennych PK_DB_*."""
    db_url = os.environ.get('DATABASE_URL', '').strip()
    if db_url:
        parsed = urlparse(db_url)
        query = parse_qs(parsed.query)
        options = {}
        sslmode = (query.get('sslmode') or [os.environ.get('PK_DB_SSLMODE', '')])[0].strip()
        if sslmode:
            options['sslmode'] = sslmode
        return {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': unquote(parsed.path.lstrip('/')),
            'USER': unquote(parsed.username or ''),
            'PASSWORD': unquote(parsed.password or ''),
            'HOST': parsed.hostname or '127.0.0.1',
            'PORT': str(parsed.port or 5432),
            'CONN_MAX_AGE': 60,
            'CONN_HEALTH_CHECKS': True,
            **({'OPTIONS': options} if options else {}),
        }
    options = {}
    sslmode = os.environ.get('PK_DB_SSLMODE', '').strip()
    if sslmode:
        options['sslmode'] = sslmode
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('PK_DB_NAME', 'rekrutacja'),
        'USER': os.environ.get('PK_DB_USER', 'pk_app'),
        'PASSWORD': os.environ.get('PK_DB_PASSWORD', ''),
        'HOST': os.environ.get('PK_DB_HOST', '127.0.0.1'),
        'PORT': os.environ.get('PK_DB_PORT', '55432'),
        'CONN_MAX_AGE': 60,
        'CONN_HEALTH_CHECKS': True,
        **({'OPTIONS': options} if options else {}),
    }


DATABASES = {'default': _database_config()}
USE_TZ = True
TIME_ZONE = 'Europe/Warsaw'
LANGUAGE_CODE = 'pl'
# Limity plików, poczta SMTP, konfiguracja REST API oraz walidatory haseł
MEDIA_ROOT = Path(os.environ.get('PK_DOCUMENTS_PATH', DATA_DIR / 'documents'))
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024 * 1024
EMAIL_HOST = os.environ.get('PK_SMTP_HOST', '')
DEFAULT_FROM_EMAIL = os.environ.get('PK_SMTP_FROM', '')
EMAIL_HOST_USER = os.environ.get('PK_SMTP_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('PK_SMTP_PASSWORD', '')
smtp_security = os.environ.get('PK_SMTP_SECURITY', 'starttls')
EMAIL_USE_TLS = smtp_security == 'starttls'
EMAIL_USE_SSL = smtp_security == 'ssl'
EMAIL_PORT = int(os.environ.get('PK_SMTP_PORT', '465' if EMAIL_USE_SSL else '587'))
EMAIL_TIMEOUT = 12
PK_MAIL_ENABLED = bool(EMAIL_HOST and DEFAULT_FROM_EMAIL)
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['admissions.auth.SessionAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'EXCEPTION_HANDLER': 'admissions.api.exception_handler',
    'DEFAULT_THROTTLE_CLASSES': ['admissions.auth.ProxyAnonThrottle'],
    'DEFAULT_THROTTLE_RATES': {'anon': '200/min', 'login': '40/min'},
    'UNAUTHENTICATED_USER': None,
}
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
# Rejestrowanie ostrzeżeń i błędów bezpieczeństwa na standardowe wyjście błędów (stderr) dla kontenerów i logów.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'stderr': {'class': 'logging.StreamHandler'},
    },
    'loggers': {
        'django.request': {'handlers': ['stderr'], 'level': 'WARNING', 'propagate': False},
        'django.security': {'handlers': ['stderr'], 'level': 'WARNING', 'propagate': False},
        'web': {'handlers': ['stderr'], 'level': 'WARNING', 'propagate': False},
    },
}
