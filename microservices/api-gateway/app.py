"""Brama API (`pk-api-gateway`) — jedyny publiczny punkt wejścia do mikroserwisów Rekrutacja PK.

Odpowiada za odbieranie całego ruchu od przeglądarek i aplikacji, rozdzielanie żądań
między główny serwis rekrutacji (`pk-admissions-core`), portal webowy (`pk-web-client`)
oraz dziennik zdarzeń (`pk-notification-audit`), a także za ochronę przed nadmiernym ruchem
(limit zapytań na IP), weryfikację uprawnień dla kanału `/events/*`, nagłówki bezpieczeństwa
oraz zbiorcze monitorowanie stanu i opóźnień wszystkich usług.
"""
from collections import deque
from http import HTTPStatus
from http.cookiejar import DefaultCookiePolicy
from http.cookies import SimpleCookie
import json
import math
import os
from pathlib import Path
import re
from threading import Lock
import time
from urllib.parse import parse_qsl, urlencode
from uuid import uuid4

import requests
from urllib3.exceptions import HTTPError as UpstreamHTTPError

VERSION = (Path(__file__).resolve().parent / 'VERSION').read_text(encoding='utf-8').strip()
MAX_BODY_BYTES = 16 * 1024 * 1024
HOP_BY_HOP = frozenset({
    'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailers', 'transfer-encoding', 'upgrade', 'host', 'content-length',
    'x-internal-token',
})
# Reguły routingu Strangler Fig: ścieżki kierowane do jądra domenowego (pk-admissions-core) vs klienta webowego.
STRANGLER_CORE_EXACT = frozenset({
    '/rejestracja', '/odzyskiwanie', '/wyloguj', '/harmonogram', '/profil', '/zgloszenia',
    '/akademiki', '/powiadomienia', '/bezpieczenstwo', '/wyglad', '/sync', '/edycja', '/faq',
})
STRANGLER_CORE_PREFIXES = (
    '/api/', '/assets/', '/static/',
    '/profil/', '/komisja/', '/pliki/', '/faq/',
)
CLIENT_CREATE_APP_RE = re.compile(r'^/zgloszenia/utworz/\d+$')
CORE_APP_DETAIL_RE = re.compile(r'^/zgloszenia/\d+(?:/legitymacja)?$')


class SlidingWindowLimiter:
    """Wielowątkowy limiter liczby żądań per IP w oknie przesuwnym 60 s (ochrona N03 przed brute-force i DoS)."""

    def __init__(self, limit_per_minute=300):
        self.limit = max(1, int(limit_per_minute))
        self._hits = {}
        self._lock = Lock()

    def allow(self, key):
        """Sprawdza, czy dany adres IP może wykonać kolejne żądanie w bieżącym 60-sekundowym oknie."""
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            # Okresowe czyszczenie nieaktywnych adresów IP chroni pamięć serwera przy dużym ruchu rozproszonym.
            if len(self._hits) > 5000:
                stale = [k for k, q in self._hits.items() if not q or q[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            return True


class GatewayMetrics:
    """Ograniczony bufor metryk opóźnień (średnia, P95) i liczników tras w pamięci dla obserwowalności N07."""

    def __init__(self, window=500):
        self._lock = Lock()
        self.requests_total = 0
        self.rate_limited_total = 0
        self.errors_total = 0
        self.routes = {}
        self._latencies = deque(maxlen=window)

    def record(self, route_name, status_code, elapsed_ms):
        """Rejestruje wynik i czas obsługi pojedynczego żądania w bieżących statystykach bramy."""
        with self._lock:
            self.requests_total += 1
            if status_code == 429:
                self.rate_limited_total += 1
            if status_code >= 500:
                self.errors_total += 1
            self.routes[route_name] = self.routes.get(route_name, 0) + 1
            self._latencies.append(elapsed_ms)

    def snapshot(self):
        """Zwraca bieżące podsumowanie ruchu, błędów oraz średniego i 95. percentyla opóźnień (P95)."""
        with self._lock:
            samples = sorted(self._latencies)
            n = len(samples)
            p95 = samples[max(0, math.ceil(0.95 * n) - 1)] if n else 0.0
            avg = (sum(samples) / n) if n else 0.0
            return {
                'service': 'pk-api-gateway',
                'version': VERSION,
                'requests_total': self.requests_total,
                'rate_limited_total': self.rate_limited_total,
                'errors_total': self.errors_total,
                'samples': n,
                'avg_ms': round(avg, 2),
                'p95_ms': round(p95, 2),
                'routes': dict(self.routes),
            }


class GatewayApp:
    """Aplikacja WSGI (PEP 3333) kierująca ruchem HTTP między 4 mikroserwisami Rekrutacji PK."""

    def __init__(self, *, core_url=None, client_url=None, events_url=None,
                 rate_limit_per_min=None, tenant_id=None, internal_event_token=None, timeout=30.0):
        self.core_url = (core_url or os.environ.get('ADMISSIONS_CORE_URL', 'http://admissions-core:8000')).rstrip('/')
        self.client_url = (client_url or os.environ.get('WEB_CLIENT_URL', 'http://web-client:8001')).rstrip('/')
        self.events_url = (events_url or os.environ.get('NOTIFICATION_AUDIT_URL', 'http://notification-audit:8002')).rstrip('/')
        self.tenant_id = (tenant_id or os.environ.get('PK_TENANT_ID', 'pk')).strip() or 'pk'
        self.internal_event_token = (
            internal_event_token if internal_event_token is not None
            else os.environ.get('PK_INTERNAL_EVENT_TOKEN', '')
        ).strip()
        self.timeout = float(timeout)
        limit = rate_limit_per_min if rate_limit_per_min is not None else int(os.environ.get('GATEWAY_RATE_LIMIT_PER_MIN', '300'))
        self.limiter = SlidingWindowLimiter(limit)
        self.metrics = GatewayMetrics()
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))

    def _extract_bearer(self, environ):
        auth = (environ.get('HTTP_AUTHORIZATION') or '').strip()
        if auth.lower().startswith('bearer ') and len(auth) > 7:
            return auth[7:].strip()
        raw_cookie = environ.get('HTTP_COOKIE', '')
        if raw_cookie:
            jar = SimpleCookie()
            jar.load(raw_cookie)
            if 'pk_session' in jar and jar['pk_session'].value:
                return jar['pk_session'].value.strip()
        return ''

    def _authenticate_user(self, environ, request_id):
        """Weryfikuje token sesji w pk-admissions-core na potrzeby brzegowej autoryzacji Zero-Trust."""
        token = self._extract_bearer(environ)
        if not token:
            return None
        try:
            resp = self.session.get(
                self.core_url + '/api/workspace?view=session',
                headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': request_id, 'Accept': 'application/json'},
                timeout=5.0,
                allow_redirects=False,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get('user'), dict):
                    return data['user']
        except Exception:
            return None
        return None

    def _client_ip(self, environ):
        fwd = environ.get('HTTP_X_FORWARDED_FOR', '').strip()
        if fwd:
            return fwd.split(',')[0].strip()
        return environ.get('REMOTE_ADDR', '127.0.0.1')

    def _json_response(self, start_response, status_code, payload, request_id, elapsed_ms, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        phrase = HTTPStatus(status_code).phrase
        headers = [
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Content-Length', str(len(body))),
            ('X-Request-ID', request_id),
            ('X-Gateway-Service', f'pk-api-gateway/{VERSION}'),
            ('X-Response-Time-Ms', f'{elapsed_ms:.2f}'),
            ('X-Content-Type-Options', 'nosniff'),
            ('X-Frame-Options', 'DENY'),
            ('Referrer-Policy', 'strict-origin-when-cross-origin'),
            ('Cache-Control', 'no-store'),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        start_response(f'{status_code} {phrase}', headers)
        return [body]

    def _probe(self, url):
        t0 = time.perf_counter()
        try:
            resp = self.session.get(url, timeout=3.0, allow_redirects=False)
            dt = round((time.perf_counter() - t0) * 1000.0, 2)
            data = resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {}
            return {'reachable': 200 <= resp.status_code < 300, 'status_code': resp.status_code, 'latency_ms': dt, 'details': data}
        except Exception as exc:
            dt = round((time.perf_counter() - t0) * 1000.0, 2)
            return {'reachable': False, 'status_code': 503, 'latency_ms': dt, 'error': type(exc).__name__}

    def _resolve_target(self, path):
        """Wyznacza docelowy mikroserwis według wzorca Strangler Fig (/events/*, ścieżki rdzenia lub klient webowy)."""
        if path.startswith('/events/') or path == '/events':
            return 'pk-notification-audit', self.events_url
        if CLIENT_CREATE_APP_RE.match(path):
            return 'pk-web-client', self.client_url
        if (
            path in ('/api', '/assets', '/static')
            or path in STRANGLER_CORE_EXACT
            or path.startswith(STRANGLER_CORE_PREFIXES)
            or CORE_APP_DETAIL_RE.match(path)
        ):
            return 'pk-admissions-core', self.core_url
        return 'pk-web-client', self.client_url

    def _read_body(self, environ):
        try:
            length = int(environ.get('CONTENT_LENGTH') or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY_BYTES:
            return None
        if length <= 0:
            return b''
        return environ['wsgi.input'].read(length)

    def __call__(self, environ, start_response):
        started = time.perf_counter()
        method = environ.get('REQUEST_METHOD', 'GET').upper()
        path = environ.get('PATH_INFO', '/') or '/'
        query = environ.get('QUERY_STRING', '')
        request_id = (environ.get('HTTP_X_REQUEST_ID') or '').strip()[:64] or str(uuid4())
        ip = self._client_ip(environ)

        if path == '/gateway/health':
            upstreams = {
                'pk-admissions-core': self._probe(self.core_url + '/api/health'),
                'pk-web-client': self._probe(self.client_url + '/client/health'),
                'pk-notification-audit': self._probe(self.events_url + '/events/health'),
            }
            core_ok = upstreams['pk-admissions-core']['reachable']
            all_ok = all(item['reachable'] for item in upstreams.values())
            status_code = 200 if core_ok else 503
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record('gateway-health', status_code, elapsed)
            return self._json_response(start_response, status_code, {
                'status': 'ok' if all_ok else ('degraded' if core_ok else 'down'),
                'service': 'pk-api-gateway',
                'version': VERSION,
                'tenant_id': self.tenant_id,
                'upstreams': upstreams,
            }, request_id, elapsed)

        if path == '/gateway/metrics':
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record('gateway-metrics', 200, elapsed)
            return self._json_response(start_response, 200, self.metrics.snapshot(), request_id, elapsed)

        if not self.limiter.allow(ip):
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record('rate-limited', 429, elapsed)
            return self._json_response(
                start_response, 429,
                {'detail': 'Przekroczono limit żądań brzegowych API Gateway. Spróbuj ponownie za chwilę.'},
                request_id, elapsed, extra_headers=[('Retry-After', '60')],
            )

        body = self._read_body(environ)
        if body is None:
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record('payload-too-large', 413, elapsed)
            return self._json_response(start_response, 413, {'detail': 'Żądanie przekracza limit 16 MB.'}, request_id, elapsed)

        # Ochrona Zero-Trust kanału zdarzeń: blokada /events/ingest z zewnątrz oraz weryfikacja ról dla /events/recent i /events/dlq.
        if path == '/events/ingest' or path.startswith('/events/ingest/'):
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record('events-blocked', 403, elapsed)
            return self._json_response(
                start_response, 403,
                {'detail': 'Kanał /events/ingest jest wyłącznie wewnętrzny (mesh-net).'},
                request_id, elapsed,
            )

        inject_internal_token = False
        if path in ('/events/recent', '/events/dlq'):
            user = self._authenticate_user(environ, request_id)
            if not user:
                elapsed = (time.perf_counter() - started) * 1000.0
                self.metrics.record('events-unauth', 401, elapsed)
                return self._json_response(
                    start_response, 401,
                    {'detail': 'Wymagane uwierzytelnienie dla odczytu zdarzeń.'},
                    request_id, elapsed,
                )
            if path == '/events/dlq' and user.get('role') not in ('admin', 'commission'):
                elapsed = (time.perf_counter() - started) * 1000.0
                self.metrics.record('events-forbidden', 403, elapsed)
                return self._json_response(
                    start_response, 403,
                    {'detail': 'Odczyt kolejki DLQ wymaga uprawnień komisji lub administratora.'},
                    request_id, elapsed,
                )
            if path == '/events/recent' and user.get('role') == 'candidate':
                params = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != 'actor_id']
                if user.get('id') is not None:
                    params.append(('actor_id', str(user['id'])))
                query = urlencode(params)
            inject_internal_token = True

        route_name, base_url = self._resolve_target(path)
        target_url = base_url + path + (f'?{query}' if query else '')

        fwd_headers = {}
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                hname = key[5:].replace('_', '-').title()
                if hname.lower() not in HOP_BY_HOP:
                    fwd_headers[hname] = value
        if environ.get('CONTENT_TYPE'):
            fwd_headers['Content-Type'] = environ['CONTENT_TYPE']
        fwd_headers.setdefault('Accept-Encoding', 'identity')
        fwd_headers['X-Request-ID'] = request_id
        fwd_headers['X-Forwarded-For'] = ip
        fwd_headers['X-Forwarded-Proto'] = environ.get('HTTP_X_FORWARDED_PROTO') or environ.get('wsgi.url_scheme', 'http')
        if environ.get('HTTP_HOST'):
            fwd_headers['X-Forwarded-Host'] = environ['HTTP_HOST']
        fwd_headers['X-PK-Tenant'] = self.tenant_id
        # Wstrzyknięcie wewnętrznego tokenu mesh-net wyłącznie dla zweryfikowanych żądań do pk-notification-audit.
        if inject_internal_token and self.internal_event_token:
            fwd_headers['X-Internal-Token'] = self.internal_event_token

        try:
            with self.session.request(
                method=method,
                url=target_url,
                headers=fwd_headers,
                data=body if method in ('POST', 'PUT', 'PATCH', 'DELETE') else None,
                timeout=self.timeout,
                allow_redirects=False,
                stream=True,
            ) as upstream:
                if upstream.is_redirect:
                    # Requests buforuje treść przy przygotowywaniu następnego żądania przekierowania.
                    content = upstream.content
                    upstream.headers.pop('Content-Encoding', None)
                else:
                    # Treść kompresowana i nagłówek Content-Encoding przechodzą razem do przeglądarki.
                    content = upstream.raw.read(decode_content=False)
        except (requests.RequestException, UpstreamHTTPError) as exc:
            elapsed = (time.perf_counter() - started) * 1000.0
            self.metrics.record(route_name, 502, elapsed)
            return self._json_response(
                start_response, 502,
                {'detail': f'Usługa docelowa {route_name} jest chwilowo niedostępna.', 'error': type(exc).__name__},
                request_id, elapsed,
            )

        elapsed = (time.perf_counter() - started) * 1000.0
        self.metrics.record(route_name, upstream.status_code, elapsed)

        # Przekazanie wszystkich ciasteczek Set-Cookie z osobna, aby nie połączyć ich w jeden błędny nagłówek.
        out_headers = []
        seen_lower = set()
        cookie_values = []
        raw_headers = getattr(upstream.raw, 'headers', None)
        if raw_headers is not None and hasattr(raw_headers, 'getlist'):
            cookie_values = raw_headers.getlist('Set-Cookie') or []
        if not cookie_values:
            orig = getattr(getattr(upstream.raw, '_original_response', None), 'msg', None)
            if orig is not None and hasattr(orig, 'get_all'):
                cookie_values = orig.get_all('Set-Cookie') or []
        if cookie_values:
            for cookie_val in cookie_values:
                out_headers.append(('Set-Cookie', cookie_val))
            seen_lower.add('set-cookie')
        for k, v in upstream.headers.items():
            kl = k.lower()
            if kl in HOP_BY_HOP or kl in seen_lower:
                continue
            out_headers.append((k, v))
            seen_lower.add(kl)

        out_headers.append(('Content-Length', str(len(content))))
        out_headers.append(('X-Request-ID', request_id))
        out_headers.append(('X-Gateway-Service', f'pk-api-gateway/{VERSION}'))
        out_headers.append(('X-Upstream-Service', route_name))
        out_headers.append(('X-Response-Time-Ms', f'{elapsed:.2f}'))
        if 'x-content-type-options' not in seen_lower:
            out_headers.append(('X-Content-Type-Options', 'nosniff'))
        if 'x-frame-options' not in seen_lower:
            out_headers.append(('X-Frame-Options', 'DENY'))
        if 'referrer-policy' not in seen_lower:
            out_headers.append(('Referrer-Policy', 'strict-origin-when-cross-origin'))

        try:
            phrase = HTTPStatus(upstream.status_code).phrase
        except ValueError:
            phrase = 'OK'
        start_response(f'{upstream.status_code} {phrase}', out_headers)
        return [content]


def create_app(**kwargs):
    """Fabryka instancji aplikacji WSGI dla bramy pk-api-gateway."""
    return GatewayApp(**kwargs)
