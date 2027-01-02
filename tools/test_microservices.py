"""Testy E2E architektury 4 mikroserwisów (API Gateway, Web Client, Notification/Audit oraz Kafka).

Uruchamiane całkowicie samodzielnie (bez Dockera i PostgreSQL) na lokalnych serwerach Waitress
na efemerycznych portach loopback. Weryfikują:
- niezależność modułów (brak importów Django/admissions w Gateway, Client i Notification/Audit),
- trasowanie Strangler-Fig w API Gateway, nagłówki X-Request-ID, X-Response-Time-Ms i OWASP, /gateway/health i /gateway/metrics,
- ograniczanie liczby żądań na brzegu sieci (HTTP 429 Too Many Requests — mierzalne kryterium N03),
- obsługę stron przez Web Client wyłącznie przez API Gateway (zero dostępu do bazy), współdzielone ciasteczko pk_session oraz ochronę CSRF i Open Redirect,
- bezpieczeństwo Zero-Trust dla /events/*: blokadę /events/ingest na bramie (403), tryb fail-closed dla X-Internal-Token, izolację IDOR po actor_id oraz DLQ tylko dla personelu,
- walidację koperty konsumenta Kafki, idempotentność (0 duplikatów), kierowanie błędów do DLQ i opóźnienie P95,
- generator konfiguracji tenanta (poprawny 16-bajtowy Base64 KRaft CLUSTER_ID) oraz integralność paczki źródłowej GitHub.
"""
import base64
from datetime import datetime, timezone
import gzip
from http import HTTPStatus
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from uuid import uuid4

import requests
from waitress import create_server

ROOT = Path(__file__).resolve().parents[1]
MS_ROOT = ROOT / 'microservices'
SAMPLE_CSS = b'body { color: #1d2d46; }\n' * 12


def _load_module(name, path, extra_sys_path=None):
    """Dynamicznie ładuje moduł mikroserwisu ze wskazanej ścieżki pliku."""
    if extra_sys_path and str(extra_sys_path) not in sys.path:
        sys.path.insert(0, str(extra_sys_path))
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _start_wsgi(app):
    """Uruchamia aplikację WSGI w serwerze Waitress na wolnym porcie loopback w wątku w tle."""
    srv = create_server(app, host='127.0.0.1', port=0, threads=6)
    port = srv.effective_port
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    return srv, f'http://127.0.0.1:{port}'


def _decode_kraft_uuid(cluster_id):
    """Dekoduje identyfikator klastra Apache Kafka KRaft z formatu URL-safe Base64 do surowych bajtów."""
    assert cluster_id and not cluster_id.startswith('-'), f'Invalid KRaft CLUSTER_ID prefix: {cluster_id!r}'
    padded = cluster_id + '=' * (-len(cluster_id) % 4)
    raw = base64.urlsafe_b64decode(padded.encode('ascii'))
    return raw


class StubAdmissionsCoreApp:
    """Lekka zaślepka HTTP imitująca JSON API pk-admissions-core oraz ścieżki WWW we wzorcu Strangler-Fig."""

    def __init__(self):
        self.created_apps = []

    def _json(self, start_response, code, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        start_response(f'{code} {HTTPStatus(code).phrase}', [
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Content-Length', str(len(body))),
        ])
        return [body]

    def _html(self, start_response, code, text):
        body = text.encode('utf-8')
        start_response(f'{code} {HTTPStatus(code).phrase}', [
            ('Content-Type', 'text/html; charset=utf-8'),
            ('Content-Length', str(len(body))),
        ])
        return [body]

    def __call__(self, environ, start_response):
        method = environ.get('REQUEST_METHOD', 'GET').upper()
        path = environ.get('PATH_INFO', '/') or '/'
        if path == '/api/health':
            return self._json(start_response, 200, {
                'ready': True, 'service': 'pk-admissions-core', 'version': '1.0', 'tenant_id': 'pk', 'kafka_enabled': True,
            })
        if path == '/static/test.css':
            body = SAMPLE_CSS
            headers = [('Content-Type', 'text/css'), ('Vary', 'Accept-Encoding'), ('ETag', 'W/"css-test"')]
            if environ.get('HTTP_IF_NONE_MATCH') == 'W/"css-test"':
                start_response('304 Not Modified', headers)
                return []
            if environ.get('HTTP_ACCEPT_ENCODING') == 'gzip':
                body = gzip.compress(body)
                headers.append(('Content-Encoding', 'gzip'))
            start_response('200 OK', headers + [('Content-Length', str(len(body)))])
            return [body]
        if path == '/api/editorial':
            return self._json(start_response, 200, {
                'discover': {
                    'hero': {'title': 'Odkryj PK Mikroserwisy', 'subtitle': 'Test hero', 'image_url': '/assets/kampus-pk.jpg'},
                    'links': {'informator_url': 'https://pk.edu.pl/', 'syllabus_url': 'https://sylabus.pk.edu.pl/', 'pg_source': 'https://pk.edu.pl/'},
                    'cards': [{'title': 'FutureLab', 'description': 'Projekty', 'action': 'Zobacz', 'url': 'https://pk.edu.pl/'}],
                },
                'campus': {
                    'hero': {'title': 'Życie na PK', 'subtitle': 'Kampusy', 'image_url': '/assets/kampus-pk.jpg'},
                    'cards': [{'title': 'Koła naukowe', 'description': 'Zespoły', 'action': 'Sprawdź', 'url': 'https://pk.edu.pl/'}],
                },
                'krakow': {
                    'hero': {'title': 'Poznaj Kraków', 'subtitle': 'Miasto', 'image_url': '/assets/krakow/panorama.jpg'},
                    'sections': [{'title': 'Centrum', 'places': [
                        {'title': 'Rynek Główny', 'description': 'Sukiennice', 'action': 'Zobacz', 'url': 'https://krakow.pl/', 'image_url': '/assets/krakow/rynek.jpg'},
                    ]}],
                },
            })
        if path == '/api/catalog':
            return self._json(start_response, 200, [{
                'id': 42, 'name': 'Informatyka', 'faculty': 'WIiM', 'faculty_name': 'Wydział Informatyki i Matematyki',
                'color': '#00679C', 'degree': 'I', 'degree_label': 'I stopień', 'mode': 'S', 'mode_label': 'Stacjonarne',
                'description': 'Algorytmy i systemy rozproszone.', 'capacity': 30, 'minimum': 20, 'fee': '85.00',
                'tuition_per_semester': None, 'open': True, 'image_url': '/assets/pracownia-komputerowa.jpg',
                'story': {'lead': 'Zbuduj system mikroserwisowy.', 'project': 'Klaster Kafka', 'career': 'Inżynier oprogramowania'},
            }])
        if path == '/api/catalog/42/related':
            return self._json(start_response, 200, [{
                'id': 43, 'name': 'Informatyka stosowana', 'faculty': 'WIMiF', 'mode_label': 'Stacjonarne',
                'color': '#5E4B8B', 'reason': 'Wspólne kwalifikacje zawodowe', 'shared': ['technik informatyk'],
                'registration': 'Zapisy do 16.06.2027, 10:00',
            }])
        if path == '/api/thresholds':
            return self._json(start_response, 200, [{
                'name': 'Informatyka', 'faculty': 'WIiM', 'degree': 'I', 'mode_label': 'Stacjonarne',
                'values': [{'round': 1, 'label': '780 pkt', 'version': 1, 'historical_cutoff': '780.00'}],
            }])
        if path == '/api/lecturers':
            return self._json(start_response, 200, {
                'people': [{'name': 'dr inż. Lena Sadowska', 'faculty': 'WIiM', 'program': 'Informatyka', 'bio': 'Bazy danych', 'themes': ['Indeksy']}],
            })
        if path == '/api/login' and method == 'POST':
            length = int(environ.get('CONTENT_LENGTH') or 0)
            payload = json.loads(environ['wsgi.input'].read(length).decode('utf-8'))
            if payload.get('email') == 'admin@demo.local':
                return self._json(start_response, 200, {'token': 'tok-admin', 'user': {'id': 1, 'email': 'admin@demo.local', 'role': 'admin'}})
            if payload.get('email') == 'kandydat@demo.local' and payload.get('password') == 'Secret12345':
                return self._json(start_response, 200, {
                    'token': 'tok-cand-123',
                    'user': {'id': 2, 'email': 'kandydat@demo.local', 'first_name': 'Anna', 'last_name': 'Kowalska', 'role': 'candidate', 'role_label': 'Kandydat'},
                })
            if payload.get('email') == 'komisja@demo.local' and payload.get('password') == 'Secret12345':
                return self._json(start_response, 200, {
                    'token': 'tok-comm-456',
                    'user': {'id': 3, 'email': 'komisja@demo.local', 'first_name': 'Jan', 'last_name': 'Komisja', 'role': 'commission', 'role_label': 'Komisja'},
                })
            return self._json(start_response, 400, {'detail': 'Błędne dane.'})
        if path == '/api/workspace':
            auth = environ.get('HTTP_AUTHORIZATION', '')
            if auth == 'Bearer tok-cand-123':
                return self._json(start_response, 200, {
                    'user': {'id': 2, 'email': 'kandydat@demo.local', 'first_name': 'Anna', 'last_name': 'Kowalska', 'role': 'candidate', 'role_label': 'Kandydat'},
                    'campaign': {'now_label': '04.06.2027, 10:00'},
                    'applications': self.created_apps,
                })
            if auth == 'Bearer tok-comm-456':
                return self._json(start_response, 200, {
                    'user': {'id': 3, 'email': 'komisja@demo.local', 'first_name': 'Jan', 'last_name': 'Komisja', 'role': 'commission', 'role_label': 'Komisja'},
                    'campaign': {'now_label': '04.06.2027, 10:00'},
                    'applications': [],
                })
            return self._json(start_response, 401, {'detail': 'Brak sesji.'})
        if path == '/api/action' and method == 'POST':
            length = int(environ.get('CONTENT_LENGTH') or 0)
            payload = json.loads(environ['wsgi.input'].read(length).decode('utf-8'))
            if payload.get('action') == 'create_application':
                self.created_apps.append({'id': 7, 'offer_id': 42, 'name': 'Informatyka', 'degree': 'I',
                                          'mode': 'Stacjonarne', 'status_label': 'Szkic'})
                return self._json(start_response, 200, {'id': 7})
            return self._json(start_response, 200, {'ok': True})
        if path in (
            '/rejestracja', '/wyloguj', '/harmonogram', '/profil', '/zgloszenia', '/zgloszenia/7', '/akademiki', '/powiadomienia',
            '/faq', '/faq/wiadomosci', '/komisja/pulpit', '/komisja/rozmowy',
        ):
            has_cookie = 'pk_session=' in environ.get('HTTP_COOKIE', '')
            return self._html(start_response, 200, f'<h1>Strangler Core Route: {path} (session={has_cookie})</h1>')
        return self._json(start_response, 404, {'detail': 'Not found'})


class MicroservicesIntegrationTests(unittest.TestCase):
    """Zestaw testów integracyjnych weryfikujących współdziałanie wszystkich czterech mikroserwisów."""
    @classmethod
    def setUpClass(cls):
        cls.gw_mod = _load_module('pk_api_gateway_app', MS_ROOT / 'api-gateway' / 'app.py', MS_ROOT / 'api-gateway')
        cls.client_mod = _load_module('pk_web_client_app', MS_ROOT / 'client-service' / 'app.py', MS_ROOT / 'client-service')
        cls.audit_dir = MS_ROOT / 'notification-audit-service'
        cls.audit_storage = _load_module('storage', cls.audit_dir / 'storage.py', cls.audit_dir)
        cls.audit_consumer = _load_module('consumer', cls.audit_dir / 'consumer.py', cls.audit_dir)
        cls.audit_mod = _load_module('pk_notification_audit_app', cls.audit_dir / 'app.py', cls.audit_dir)

        cls.internal_secret = 'ci-internal-mesh-secret-token'
        cls.store = cls.audit_storage.EventStore(db_url='', sqlite_path=':memory:')
        cls.consumer = cls.audit_consumer.KafkaAuditConsumer(cls.store, bootstrap_servers='')
        cls.audit_app = cls.audit_mod.create_app(
            store=cls.store, consumer=cls.consumer, start_consumer=False, internal_token=cls.internal_secret,
        )
        cls.audit_srv, cls.audit_url = _start_wsgi(cls.audit_app)

        cls.core_app = StubAdmissionsCoreApp()
        cls.core_srv, cls.core_url = _start_wsgi(cls.core_app)

        cls.client_app = cls.client_mod.create_app(gateway_url='http://127.0.0.1:1')
        cls.client_srv, cls.client_url = _start_wsgi(cls.client_app)

        cls.gw_app = cls.gw_mod.create_app(
            core_url=cls.core_url,
            client_url=cls.client_url,
            events_url=cls.audit_url,
            internal_event_token=cls.internal_secret,
            rate_limit_per_min=500,
        )
        cls.gw_srv, cls.gw_url = _start_wsgi(cls.gw_app)
        cls.client_app.gateway_url = cls.gw_url

    @classmethod
    def tearDownClass(cls):
        for srv in (cls.gw_srv, cls.client_srv, cls.core_srv, cls.audit_srv):
            srv.close()

    def test_01_microservice_independence_no_django_imports(self):
        for rel in ('api-gateway/app.py', 'client-service/app.py', 'notification-audit-service/app.py',
                    'notification-audit-service/storage.py', 'notification-audit-service/consumer.py'):
            src = (MS_ROOT / rel).read_text(encoding='utf-8')
            self.assertNotIn('import django', src, f'{rel} must remain independent of Django')
            self.assertNotIn('from django', src, f'{rel} must remain independent of Django')
            self.assertNotIn('from admissions', src, f'{rel} must remain independent of admissions monolith')

    def test_02_gateway_health_metrics_and_headers(self):
        resp = requests.get(f'{self.gw_url}/gateway/health', timeout=5)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['service'], 'pk-api-gateway')
        self.assertTrue(data['upstreams']['pk-admissions-core']['reachable'])
        self.assertTrue(data['upstreams']['pk-web-client']['reachable'])
        self.assertTrue(data['upstreams']['pk-notification-audit']['reachable'])
        self.assertFalse(data['upstreams']['pk-web-client']['details']['db_access'])
        self.assertTrue(data['upstreams']['pk-notification-audit']['details']['internal_auth_configured'])
        self.assertIn('X-Request-ID', resp.headers)
        self.assertIn('X-Response-Time-Ms', resp.headers)
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')

        metrics = requests.get(f'{self.gw_url}/gateway/metrics', timeout=5).json()
        self.assertGreaterEqual(metrics['requests_total'], 1)
        self.assertIn('p95_ms', metrics)

    def test_03_web_client_pages_auth_and_zero_db_flow_through_gateway(self):
        for route, expected in (
            ('/', 'Odkryj PK Mikroserwisy'),
            ('/kierunki', 'Informatyka'),
            ('/kierunki/42', 'Klaster Kafka'),
            ('/progi', '780 pkt'),
            ('/wykladowcy', 'dr inż. Lena Sadowska'),
            ('/zycie-na-pk', 'Koła naukowe'),
            ('/krakow', 'Rynek Główny'),
        ):
            r = requests.get(f'{self.gw_url}{route}', timeout=5)
            self.assertEqual(r.status_code, 200, f'Route {route} failed')
            self.assertIn(expected, r.text)
            self.assertEqual(r.headers.get('X-Upstream-Service'), 'pk-web-client')

        sess = requests.Session()
        login_page = sess.get(f'{self.gw_url}/logowanie', timeout=5)
        self.assertEqual(login_page.status_code, 200)
        csrf = sess.cookies.get('pk_client_csrf')
        self.assertTrue(csrf)

        # Brak tokenu CSRF zostaje odrzucony kodem 403.
        bad_csrf = sess.post(f'{self.gw_url}/logowanie', data={'email': 'kandydat@demo.local', 'password': 'Secret12345'}, timeout=5)
        self.assertEqual(bad_csrf.status_code, 403)

        # Logowanie administratora jest zablokowane w kliencie WWW.
        adm_try = sess.post(f'{self.gw_url}/logowanie', data={'csrf': csrf, 'email': 'admin@demo.local', 'password': 'x'}, timeout=5)
        self.assertIn('wyłącznie w aplikacji desktopowej', adm_try.text)

        # Zabezpieczenie Open Redirect neutralizuje zewnętrzny adres next; ustawiane jest współdzielone ciasteczko pk_session.
        ok_login = sess.post(
            f'{self.gw_url}/logowanie',
            data={'csrf': csrf, 'email': 'kandydat@demo.local', 'password': 'Secret12345', 'next': 'https://evil.example/'},
            timeout=5,
        )
        self.assertEqual(ok_login.status_code, 200)
        self.assertEqual(sess.cookies.get('pk_session'), 'tok-cand-123')
        self.assertIn('Anna Kowalska', ok_login.text)
        self.assertIn('04.06.2027, 10:00', ok_login.text)
        self.assertIn('Strumień zdarzeń Apache Kafka', ok_login.text)
        offers = sess.get(f'{self.gw_url}/kierunki/42', timeout=5)
        self.assertIn('href="#pokrewne-kierunki"', offers.text)
        self.assertIn('technik informatyk', offers.text)
        created = sess.post(f'{self.gw_url}/zgloszenia/utworz/42', data={'csrf': csrf}, timeout=5)
        self.assertTrue(created.url.endswith('/zgloszenia/7'))
        self.assertEqual(created.headers.get('X-Upstream-Service'), 'pk-admissions-core')

        # Współdzielone ciasteczko pk_session działa spójnie także na trasach rdzenia Strangler-Fig.
        prof = sess.get(f'{self.gw_url}/profil', timeout=5)
        self.assertEqual(prof.status_code, 200)
        self.assertEqual(prof.headers.get('X-Upstream-Service'), 'pk-admissions-core')
        self.assertIn('session=True', prof.text)

        # Wylogowanie z klienta WWW działa pod dedykowaną trasą /client/wyloguj (nie koliduje z CSRF Django na /wyloguj).
        logged_out = sess.post(f'{self.gw_url}/client/wyloguj', data={'csrf': csrf}, allow_redirects=False, timeout=5)
        self.assertEqual(logged_out.status_code, 302)
        self.assertEqual(logged_out.headers.get('X-Upstream-Service'), 'pk-web-client')
        self.assertFalse(sess.cookies.get('pk_session'))

        # Logowanie komisji przekierowuje bezpośrednio na /komisja/pulpit (rdzeń Strangler-Fig).
        comm_sess = requests.Session()
        comm_sess.get(f'{self.gw_url}/logowanie', timeout=5)
        comm_csrf = comm_sess.cookies.get('pk_client_csrf')
        comm_login = comm_sess.post(
            f'{self.gw_url}/logowanie',
            data={'csrf': comm_csrf, 'email': 'komisja@demo.local', 'password': 'Secret12345'},
            timeout=5,
        )
        self.assertEqual(comm_login.status_code, 200)
        self.assertIn('Strangler Core Route: /komisja/pulpit (session=True)', comm_login.text)

    def test_gateway_preserves_compressed_stylesheets_and_etags(self):
        url = f'{self.gw_url}/static/test.css'
        with requests.get(url, headers={'Accept-Encoding': 'gzip'}, stream=True, timeout=5) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Content-Encoding'], 'gzip')
            encoded = response.raw.read(decode_content=False)
            self.assertEqual(gzip.decompress(encoded), SAMPLE_CSS)
            self.assertEqual(int(response.headers['Content-Length']), len(encoded))
            etag = response.headers['ETag']
        plain = requests.get(url, headers={'Accept-Encoding': 'identity'}, timeout=5)
        self.assertNotIn('Content-Encoding', plain.headers)
        self.assertEqual(plain.content, SAMPLE_CSS)
        cached = requests.get(url, headers={'Accept-Encoding': 'gzip', 'If-None-Match': etag}, timeout=5)
        self.assertEqual(cached.status_code, 304)
        self.assertIn('Accept-Encoding', cached.headers['Vary'])
        self.assertEqual(cached.content, b'')

    def test_04_kafka_consumer_idempotency_dlq_and_zero_trust_auth(self):
        # 1. Publiczna brama bezwarunkowo blokuje /events/ingest, nawet jeśli klient poda sekretny token.
        blocked = requests.post(
            f'{self.gw_url}/events/ingest',
            json={'event_id': 'x'},
            headers={'X-Internal-Token': self.internal_secret},
            timeout=5,
        )
        self.assertEqual(blocked.status_code, 403)

        # 2. Bezpośrednie wywołanie wewnętrznego ingest bez tokenu kończy się odmową fail-closed (403).
        direct_no_tok = requests.post(f'{self.audit_url}/events/ingest', json={'event_id': 'x'}, timeout=5)
        self.assertEqual(direct_no_tok.status_code, 403)

        # 3. Kontrola fail-closed: przy pustym PK_INTERNAL_EVENT_TOKEN wszystkie chronione trasy muszą zwracać 403.
        unconfigured_audit = self.audit_mod.create_app(
            store=self.audit_storage.EventStore(db_url='', sqlite_path=':memory:'),
            start_consumer=False,
            internal_token='',
        )
        u_srv, u_url = _start_wsgi(unconfigured_audit)
        try:
            self.assertEqual(requests.post(f'{u_url}/events/ingest', json={'event_id': 'x'}, timeout=5).status_code, 403)
            self.assertEqual(requests.get(f'{u_url}/events/recent', timeout=5).status_code, 403)
            self.assertEqual(requests.get(f'{u_url}/events/dlq', timeout=5).status_code, 403)
        finally:
            u_srv.close()

        # 4. Wewnętrzny ingest z poprawnym tokenem przetwarza zdarzenia, deduplikuje powtórki i kieruje błędy do DLQ.
        headers = {'X-Internal-Token': self.internal_secret}
        ev_ranking = {
            'event_id': str(uuid4()), 'schema_version': '1.0',
            'topic': 'pk.admissions.rankings', 'event_type': 'publication.created',
            'occurred_at': datetime.now(timezone.utc).isoformat(),
            'tenant_id': 'pk', 'entity': '42', 'actor_id': 3, 'actor_role': 'commission',
            'payload': {'round': 1, 'version': 1},
        }
        ev_cand_own = {
            'event_id': str(uuid4()), 'schema_version': '1.0',
            'topic': 'pk.admissions.applications', 'event_type': 'application.submitted',
            'occurred_at': datetime.now(timezone.utc).isoformat(),
            'tenant_id': 'pk', 'entity': '7', 'actor_id': 2, 'actor_role': 'candidate',
            'payload': {'offer_id': 42},
        }
        ev_other_cand = {
            'event_id': str(uuid4()), 'schema_version': '1.0',
            'topic': 'pk.admissions.applications', 'event_type': 'application.submitted',
            'occurred_at': datetime.now(timezone.utc).isoformat(),
            'tenant_id': 'pk', 'entity': '999', 'actor_id': 99, 'actor_role': 'candidate',
            'payload': {'offer_id': 42},
        }
        first = requests.post(f'{self.audit_url}/events/ingest', json=ev_ranking, headers=headers, timeout=5)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['status'], 'processed')

        replay = requests.post(f'{self.audit_url}/events/ingest', json=ev_ranking, headers=headers, timeout=5)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()['status'], 'duplicate')

        self.assertEqual(requests.post(f'{self.audit_url}/events/ingest', json=ev_cand_own, headers=headers, timeout=5).status_code, 200)
        self.assertEqual(requests.post(f'{self.audit_url}/events/ingest', json=ev_other_cand, headers=headers, timeout=5).status_code, 200)

        bad = requests.post(f'{self.audit_url}/events/ingest', data=b'{not-valid-json', headers=headers, timeout=5)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()['status'], 'dlq')

        # 5. Kontrola Zero-Trust w bramie dla /events/recent oraz /events/dlq.
        self.assertEqual(requests.get(f'{self.gw_url}/events/recent', timeout=5).status_code, 401)
        self.assertEqual(requests.get(f'{self.gw_url}/events/recent', headers={'X-Internal-Token': self.internal_secret}, timeout=5).status_code, 401)
        self.assertEqual(requests.get(f'{self.gw_url}/events/dlq', timeout=5).status_code, 401)

        # Kandydat nie ma dostępu do DLQ (403) ani do zdarzeń innych kandydatów (ochrona przed IDOR).
        cand_hdr = {'Authorization': 'Bearer tok-cand-123'}
        self.assertEqual(requests.get(f'{self.gw_url}/events/dlq', headers=cand_hdr, timeout=5).status_code, 403)
        cand_recent = requests.get(f'{self.gw_url}/events/recent?actor_id=99', headers=cand_hdr, timeout=5)
        self.assertEqual(cand_recent.status_code, 200)
        cand_ids = {e['event_id'] for e in cand_recent.json()['events']}
        self.assertIn(ev_cand_own['event_id'], cand_ids)
        self.assertIn(ev_ranking['event_id'], cand_ids)
        self.assertNotIn(ev_other_cand['event_id'], cand_ids)

        # Komisja i personel odczytują pełny strumień ostatnich zdarzeń oraz kolejkę DLQ.
        comm_hdr = {'Authorization': 'Bearer tok-comm-456'}
        staff_recent = requests.get(f'{self.gw_url}/events/recent', headers=comm_hdr, timeout=5)
        self.assertEqual(staff_recent.status_code, 200)
        self.assertEqual(len(staff_recent.json()['events']), 3)

        staff_dlq = requests.get(f'{self.gw_url}/events/dlq', headers=comm_hdr, timeout=5)
        self.assertEqual(staff_dlq.status_code, 200)
        self.assertEqual(len(staff_dlq.json()['entries']), 1)

        # Metryki operacyjne bez PII pozostają dostępne i potwierdzają opóźnienie P95 < 3000 ms.
        metrics = requests.get(f'{self.gw_url}/events/metrics', timeout=5).json()
        self.assertEqual(metrics['processed_total'], 3)
        self.assertEqual(metrics['duplicates_skipped'], 1)
        self.assertEqual(metrics['dlq_total'], 1)
        self.assertLess(metrics['p95_latency_ms'], 3000.0)

    def test_05_gateway_edge_rate_limiting_returns_429(self):
        strict_gw = self.gw_mod.create_app(
            core_url=self.core_url, client_url=self.client_url, events_url=self.audit_url,
            rate_limit_per_min=3,
        )
        srv, url = _start_wsgi(strict_gw)
        try:
            statuses = [requests.get(f'{url}/api/health', timeout=5).status_code for _ in range(5)]
            self.assertEqual(statuses[:3], [200, 200, 200])
            self.assertEqual(statuses[3:], [429, 429])
        finally:
            srv.close()

    def test_06_tenant_provisioning_tool(self):
        with TemporaryDirectory() as tmp:
            out_env = Path(tmp) / '.env.tenant-agh'
            res = subprocess.run(
                [sys.executable, str(ROOT / 'tools' / 'provision_tenant.py'),
                 '--tenant', 'agh', '--port', '8085', '--domain', 'rekrutacja.agh.example.edu.pl',
                 '--output', str(out_env)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn('pk-tenant-agh', res.stdout)
            text = out_env.read_text(encoding='utf-8')
            kv = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
            self.assertEqual(kv['TENANT_ID'], 'agh')
            self.assertEqual(kv['TENANT_PORT'], '8085')
            self.assertTrue(kv['PK_SECRET_KEY'])
            self.assertTrue(kv['PK_INTERNAL_EVENT_TOKEN'])
            self.assertTrue(kv['ADMISSIONS_APP_DB_PASSWORD'])
            # Weryfikacja, że wygenerowany identyfikator KRaft CLUSTER_ID jest poprawnym 16-bajtowym UUID Base64.
            self.assertEqual(len(_decode_kraft_uuid(kv['KAFKA_CLUSTER_ID'])), 16)

    def test_07_strangler_fig_routing_and_packaging_integrity(self):
        # Trasy Strangler-Fig kierowane są do pk-admissions-core, a zmigrowany portal do pk-web-client.
        for core_path in (
            '/rejestracja', '/wyloguj', '/harmonogram', '/profil', '/zgloszenia', '/zgloszenia/7', '/akademiki', '/powiadomienia',
            '/faq', '/faq/wiadomosci', '/komisja/pulpit', '/komisja/rozmowy',
        ):
            r = requests.get(f'{self.gw_url}{core_path}', timeout=5)
            self.assertEqual(r.status_code, 200, f'Strangler route {core_path} failed')
            self.assertEqual(r.headers.get('X-Upstream-Service'), 'pk-admissions-core')

        # Domyślny KRaft CLUSTER_ID w docker-compose.yml i .env.tenant.example musi dekodować się do 16 bajtów.
        compose_text = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
        m = re.search(r'KAFKA_CLUSTER_ID:-([A-Za-z0-9_-]+)', compose_text)
        self.assertIsNotNone(m)
        self.assertEqual(len(_decode_kraft_uuid(m.group(1))), 16)
        env_ex = (ROOT / '.env.tenant.example').read_text(encoding='utf-8')
        m2 = re.search(r'^KAFKA_CLUSTER_ID=([A-Za-z0-9_-]+)$', env_ex, re.M)
        self.assertIsNotNone(m2)
        self.assertEqual(len(_decode_kraft_uuid(m2.group(1))), 16)

        # Paczkowanie źródeł dla GitHub zawiera warstwę mikroserwisów v2.0, CI i Dockera bez wycieku sekretów.
        pkg = _load_module('pk_package_source', ROOT / 'tools' / 'package_source.py', ROOT / 'tools')
        rels = {p.relative_to(ROOT).as_posix() for p in pkg.public_files()}
        for required in (
            '.github/workflows/ci.yml',
            'docker-compose.yml',
            'docker-compose.tenant.yml',
            '.dockerignore',
            '.env.tenant.example',
            'microservices/api-gateway/Dockerfile',
            'microservices/api-gateway/VERSION',
            'microservices/client-service/app.py',
            'microservices/admissions-service/entrypoint.sh',
            'microservices/notification-audit-service/schema.sql',
            'microservices/notification-audit-service/erd.mmd',
            'architecture/ARCHITEKTURA-MIKROSERWISY.md',
            'architecture/CYKL-ZYCIA-I-TESTOWANIE.md',
            'architecture/KONTEKST-BIZNESOWY-I-RYZYKA.md',
            'web/static/web/vendor/alpine.min.js',
            'web/static/web/vendor/htmx.min.js',
        ):
            self.assertIn(required, rels, f'Missing from package_source.py export: {required}')
        self.assertFalse(any(p.startswith('runtime/') or p.startswith('.env.tenant-') for p in rels))


if __name__ == '__main__':
    unittest.main(verbosity=2)
