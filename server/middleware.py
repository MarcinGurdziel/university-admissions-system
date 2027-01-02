"""Warstwa pośrednia (middleware) odpowiedzialna za bezpieczeństwo HTTP i granice zaufania proxy.

Chroni główny serwis rekrutacji przed podszywaniem się pod nagłówki `X-Forwarded-*` z niezaufanych
źródeł, wyznacza prawdziwy adres IP użytkownika do limitowania zapytań oraz dokłada do odpowiedzi
nagłówki bezpieczeństwa OWASP (CSP, X-Frame-Options, HSTS, blokadę pamięci podręcznej dla widoków
prywatnych). Podpinany bezpośrednio w `server/settings.py`.
"""
from ipaddress import ip_address
import os


def _trust_proxy():
    return os.environ.get('PK_TRUST_PROXY', '').strip().lower() in ('1', 'true', 'yes') or (
        os.environ.get('PK_CLOUD', '').strip().lower() in ('1', 'true', 'yes')
    )


def is_loopback(remote_addr):
    """Sprawdza, czy podany adres IP jest lokalnym adresem zwrotnym (np. 127.0.0.1 lub ::1)."""
    if not remote_addr:
        return False
    try:
        return ip_address(remote_addr.strip()).is_loopback
    except ValueError:
        return False


def _is_ip_host(host):
    bare = (host or '').split(':')[0].strip('[]')
    try:
        ip_address(bare)
        return True
    except ValueError:
        return False


def client_ip(request):
    """Wyznacza rzeczywisty adres IP klienta z uwzględnieniem zaufanych serwerów proxy."""
    remote = request.META.get('REMOTE_ADDR', '')
    if is_loopback(remote) or _trust_proxy():
        forwarded = request.META.get('HTTP_CF_CONNECTING_IP') or request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded:
            first = forwarded.split(',')[0].strip()
            try:
                return str(ip_address(first))
            except ValueError:
                pass
    return remote or '127.0.0.1'


class LocalProxyMiddleware:
    """Usuwa niezaufane nagłówki X-Forwarded-*, chyba że żądanie pochodzi z loopback lub zaufanego proxy/bramy."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not is_loopback(request.META.get('REMOTE_ADDR')) and not _trust_proxy():
            for header in (
                'HTTP_X_FORWARDED_PROTO',
                'HTTP_X_FORWARDED_HOST',
                'HTTP_X_FORWARDED_FOR',
                'HTTP_X_FORWARDED_PORT',
                'HTTP_FORWARDED',
                'HTTP_CF_CONNECTING_IP',
            ):
                request.META.pop(header, None)
        return self.get_response(request)


# Polityka Content-Security-Policy dla odpowiedzi HTML oraz prefiksy ścieżek prywatnych (no-store)
_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

_SENSITIVE_PREFIXES = (
    '/api/', '/logowanie', '/rejestracja', '/odzyskiwanie', '/bezpieczenstwo',
    '/pulpit', '/profil', '/zgloszenia', '/akademiki', '/powiadomienia',
    '/komisja/', '/pliki/', '/sync',
)


class SecurityHeadersMiddleware:
    """Dodaje nagłówki bezpieczeństwa HTTP (defense-in-depth), wyłącza cache dla widoków prywatnych oraz wymusza Secure na ciasteczku CSRF i HSTS dla HTTPS."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('X-Content-Type-Options', 'nosniff')
        response.setdefault('X-Frame-Options', 'DENY')
        response.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()')

        content_type = (response.get('Content-Type') or '').lower()
        if content_type.startswith('text/html'):
            response.setdefault('Content-Security-Policy', _HTML_CSP)

        # Wyłączenie pamięci podręcznej dla widoków prywatnych i sesji zalogowanych użytkowników
        path = request.path or ''
        is_sensitive = (
            path.startswith(_SENSITIVE_PREFIXES)
            or bool(request.COOKIES.get('pk_session'))
            or bool(getattr(request, 'web_user', None))
        )
        if is_sensitive and not path.startswith(('/assets/', '/static/')):
            response.setdefault('Cache-Control', 'no-store, max-age=0')
            response.setdefault('Pragma', 'no-cache')

        # Oznaczenie ciasteczka CSRF jako Secure oraz dodanie HSTS przy połączeniu HTTPS
        if request.is_secure():
            if 'csrftoken' in response.cookies:
                response.cookies['csrftoken']['secure'] = True
            host = request.META.get('HTTP_HOST', '')
            if host and not _is_ip_host(host) and not host.startswith('localhost'):
                response.setdefault('Strict-Transport-Security', 'max-age=86400')

        return response
