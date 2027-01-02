"""Uwierzytelnianie, obsługa sesji w ciasteczkach i zabezpieczenia widoków portalu webowego.

Odpowiada za rozpoznawanie zalogowanego użytkownika (kandydata lub członka komisji),
wyświetlanie jednorazowych komunikatów po akcjach (flash), ochronę przed nadmierną liczbą
prób logowania oraz bezpieczne przekierowania. Współdzieli tabelę sesji z modułem
``admissions`` (bez dodatkowych tabel w bazie), a dostęp administratorów blokuje wyłącznie
na rzecz aplikacji desktopowej.
"""
from functools import wraps
import hashlib
from urllib.parse import urlencode, urlsplit
from django.core.cache import cache
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from admissions.models import Campaign, Session
from admissions import services
from server.middleware import client_ip

COOKIE_NAME = 'pk_session'
FLASH_COOKIE = 'pk_flash'
CAMPAIGN_COOKIE = 'pk_campaign'
WEB_ALLOWED_ROLES = ('candidate', 'commission')
_signer = TimestampSigner(salt='pk-web-flash')


def get_web_session(request):
    """Weryfikuje ciasteczko sesyjne (SHA-256) i wymusza izolację ról dozwolonych w portalu webowym."""
    raw = request.COOKIES.get(COOKIE_NAME, '')
    if not raw or len(raw) > 200:
        return None, None
    # W bazie przechowujemy wyłącznie skrót tokenu, aby wyciek tabeli nie pozwalał przejąć sesji.
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    session = (Session.objects.select_related('user')
               .filter(key_hash=digest, expires_at__gt=timezone.now(), user__is_active=True)
               .first())
    if not session or session.user.role not in WEB_ALLOWED_ROLES:
        return None, None
    return session.user, session


def attach_web_user(request):
    """Dołącza do żądania aktywnego użytkownika portalu oraz jego sesję (z buforowaniem w obrębie żądania)."""
    if not hasattr(request, 'web_user'):
        user, session = get_web_session(request)
        request.web_user = user
        request.web_session = session
    return request.web_user


def set_session_cookie(response, raw_token, request):
    """Zapisuje ciasteczko sesji z flagami HttpOnly, SameSite=Lax oraz Secure przy HTTPS."""
    response.set_cookie(
        COOKIE_NAME, raw_token,
        max_age=4 * 3600, httponly=True, samesite='Lax',
        secure=request.is_secure(), path='/',
    )
    return response


def clear_session_cookie(response):
    """Usuwa z przeglądarki ciasteczko sesji przy wylogowaniu lub wygaśnięciu uprawnień."""
    response.delete_cookie(COOKIE_NAME, path='/', samesite='Lax')
    return response


def set_flash(response, message, level='info', request=None):
    """Zapisuje w podpisanym ciasteczku krótki komunikat (sukces/ostrzeżenie/błąd) do wyświetlenia po przekierowaniu."""
    payload = _signer.sign_object({'level': level, 'text': str(message)})
    response.set_cookie(
        FLASH_COOKIE, payload,
        max_age=60, httponly=True, samesite='Lax',
        secure=bool(request and request.is_secure()), path='/',
    )
    return response


def consume_flash(request):
    """Odczytuje i weryfikuje podpis jednorazowego komunikatu flash przesłanego w ciasteczku."""
    raw = request.COOKIES.get(FLASH_COOKIE, '')
    if not raw:
        return None
    try:
        data = _signer.unsign_object(raw, max_age=60)
        if isinstance(data, dict) and 'text' in data:
            return data
    except (BadSignature, SignatureExpired, ValueError):
        pass
    return None


def redirect_with_flash(url, message, level='success', request=None):
    """Przekierowuje użytkownika na wskazany adres i dołącza komunikat o wyniku wykonanej operacji."""
    response = redirect(url)
    return set_flash(response, message, level=level, request=request)


_NON_PAGE_PATHS = (
    '/sync', '/wyloguj', '/edycja', '/logowanie', '/rejestracja', '/odzyskiwanie', '/wyglad',
    '/komisja/eksport-csv', '/profil/zdjecie', '/profil/dokument', '/faq/wiadomosci', '/komisja/rozmowy/lista',
)
_NON_PAGE_PREFIXES = ('/pliki/', '/api/', '/zgloszenia/utworz/')


def _is_navigable_page_path(path):
    """Sprawdza, czy ścieżka wskazuje pełną stronę portalu (wyklucza fragmenty HTMX, pliki i akcje POST)."""
    clean = (path or '').rstrip('/') or '/'
    if clean in _NON_PAGE_PATHS:
        return False
    if any(clean.startswith(prefix) for prefix in _NON_PAGE_PREFIXES):
        return False
    if clean.startswith('/komisja/kierunki/') and clean.endswith(('/publikuj', '/przyjeci.csv')):
        return False
    if clean.startswith('/komisja/rozmowy/') and clean.endswith('/wiadomosci'):
        return False
    return True


def safe_redirect_target(request, target, default='/'):
    """Waliduje docelowy adres przekierowania, chroniąc przed Open Redirect i przekierowaniem na fragmenty HTMX."""
    raw = (target or '').strip()
    if raw and not raw.startswith('//') and '\\' not in raw and url_has_allowed_host_and_scheme(
        raw, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        if _is_navigable_page_path(urlsplit(raw).path):
            return raw
    return default


def _bump_rate_counter(key, limit, window):
    if cache.add(key, 1, timeout=window):
        return False
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window)
        return False
    return count > limit


def login_rate_limited(request, *, scope='login', limit=40, window=60, account='', account_limit=20):
    """Ogranicza liczbę prób (rate limiting) osobno dla adresu IP klienta i dla wskazanego konta."""
    ip_key = f'web-throttle:{scope}:ip:{client_ip(request)}'
    if _bump_rate_counter(ip_key, limit, window):
        return True
    acct = (account or '').strip().lower()
    if acct:
        acct_digest = hashlib.sha256(acct.encode('utf-8')).hexdigest()[:24]
        acct_key = f'web-throttle:{scope}:acct:{acct_digest}'
        if _bump_rate_counter(acct_key, account_limit, window):
            return True
    return False


def selected_campaign(request):
    """Zwraca wybraną przez użytkownika edycję rekrutacji (z parametru lub ciasteczka) albo bieżącą domyślną."""
    value = request.GET.get('campaign_id') or request.POST.get('campaign_id') or request.COOKIES.get(CAMPAIGN_COOKIE)
    if value and str(value).isdigit():
        found = Campaign.objects.filter(pk=int(value)).first()
        if found:
            return found
    return services.current_campaign()


def web_view(roles=None):
    """Dekorator widoków portalu: dołącza web_user/web_session, egzekwuje izolację ról i obsługuje przekierowania HTMX."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            user = attach_web_user(request)
            if roles is not None:
                if user is None:
                    if request.headers.get('HX-Request') == 'true':
                        # Dla zapytań HTMX (np. /sync) celem powrotu jest bieżąca strona przeglądarki, nigdy fragment częściowy.
                        current_url = request.headers.get('HX-Current-URL', '')
                        next_target = ''
                        if current_url and url_has_allowed_host_and_scheme(
                            current_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
                        ):
                            parsed = urlsplit(current_url)
                            rel = parsed.path + (f'?{parsed.query}' if parsed.query else '')
                            if _is_navigable_page_path(parsed.path):
                                next_target = rel
                        login_url = ('/logowanie?' + urlencode({'next': next_target})) if next_target else '/logowanie'
                        resp = HttpResponse(status=401)
                        resp['HX-Redirect'] = login_url
                        clear_session_cookie(resp)
                        set_flash(resp, 'Sesja wygasła lub została zakończona. Zaloguj się ponownie.', 'warn', request)
                        return resp
                    next_target = safe_redirect_target(request, request.get_full_path(), '')
                    login_url = ('/logowanie?' + urlencode({'next': next_target})) if next_target else '/logowanie'
                    resp = redirect(login_url)
                    clear_session_cookie(resp)
                    return resp
                if user.role not in roles:
                    return render(request, 'web/error.html', {
                        'title': 'Brak uprawnień',
                        'message': 'Ta część portalu jest niedostępna dla Twojej roli.',
                    }, status=403)
            response = view_func(request, *args, **kwargs)
            # Czyścimy jednorazowy komunikat flash po wyświetleniu strony, jeśli widok nie ustawił nowego.
            if request.COOKIES.get(FLASH_COOKIE) and FLASH_COOKIE not in response.cookies:
                response.delete_cookie(FLASH_COOKIE, path='/', samesite='Lax')
            return response
        return wrapped
    return decorator
