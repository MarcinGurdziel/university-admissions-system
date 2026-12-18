"""Samodzielne testy jednostkowe warstwy sieciowej, middleware proxy, zasobów statycznych i szablonów WWW."""
import ast
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.middleware import LocalProxyMiddleware, client_ip, is_loopback


def test_proxy_middleware():
    """Sprawdza obsługę nagłówków proxy z loopback (cloudflared) oraz usuwanie sfałszowanych nagłówków z LAN."""
    assert is_loopback('127.0.0.1') and is_loopback('::1')
    assert not is_loopback('192.168.1.20') and not is_loopback('')

    class DummyRequest:
        def __init__(self, meta):
            self.META = dict(meta)

    # Pośrednik na loopback (cloudflared) -> akceptacja CF-Connecting-IP / X-Forwarded-For.
    req_tunnel = DummyRequest({
        'REMOTE_ADDR': '127.0.0.1',
        'HTTP_CF_CONNECTING_IP': '203.0.113.42',
        'HTTP_X_FORWARDED_PROTO': 'https',
    })
    assert client_ip(req_tunnel) == '203.0.113.42'
    mw = LocalProxyMiddleware(lambda r: r)
    mw(req_tunnel)
    assert req_tunnel.META.get('HTTP_X_FORWARDED_PROTO') == 'https'

    # Klient spoza loopback -> usunięcie podszytych nagłówków proxy.
    req_lan = DummyRequest({
        'REMOTE_ADDR': '192.168.1.55',
        'HTTP_CF_CONNECTING_IP': '1.2.3.4',
        'HTTP_X_FORWARDED_PROTO': 'https',
        'HTTP_X_FORWARDED_HOST': 'evil.example',
    })
    assert client_ip(req_lan) == '192.168.1.55'
    mw(req_lan)
    assert 'HTTP_X_FORWARDED_PROTO' not in req_lan.META
    assert 'HTTP_X_FORWARDED_HOST' not in req_lan.META
    assert 'HTTP_CF_CONNECTING_IP' not in req_lan.META


def test_networking_parsing():
    """Weryfikuje parsowanie adresów i URL-i, priorytetyzację adresów LAN oraz wzorzec szybkich tuneli."""
    # Test logiki czystego Pythona z networking.py bez wymagania biblioteki cryptography w minimalnym środowisku.
    source = (ROOT / 'networking.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    func_names = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    expected = {
        'addresses', 'lan_ipv4_addresses', 'prepare_tls', 'connection_profile',
        'import_profile', 'read_profile', 'save_profile', 'advertise_team_server',
        'discover_team_servers', 'team_pairing_code', 'parse_team_address',
        'parse_server_target', 'validate_public_url', 'connect_public_server',
        'connect_team_server', 'connect_server', 'reconnect_team_server',
        'find_cloudflared', 'CloudflareTunnel', 'register_csrf_origins', 'serve_https',
    }
    missing = expected - func_names
    assert not missing, f'Missing symbols in networking.py: {missing}'

    # Wykonanie czysto pythonowego podzbioru funkcji parsowania adresów, sortowania LAN i dopasowania URL tunelu.
    import ipaddress, re, socket
    from urllib.parse import urlsplit
    ns = {'ipaddress': ipaddress, 're': re, 'socket': socket, 'urlsplit': urlsplit, 'TEAM_PORT': 58443}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(name in targets for name in ('_HOSTNAME_RE', '_TRYCLOUDFLARE_RE')):
                exec(compile(ast.Module([node], []), 'networking.py', 'exec'), ns)
        elif isinstance(node, ast.FunctionDef) and node.name in (
            '_primary_ipv4', '_lan_ip_sort_key', 'parse_team_address',
            'parse_server_target', 'validate_public_url', 'lan_ipv4_addresses',
        ):
            exec(compile(ast.Module([node], []), 'networking.py', 'exec'), ns)

    assert ns['parse_server_target']('192.168.1.20') == ('lan', '192.168.1.20', 58443)
    assert ns['parse_server_target']('https://192.168.1.20:58443') == ('lan', '192.168.1.20', 58443)
    assert ns['parse_server_target']('https://abc-def.trycloudflare.com') == ('public_https', 'abc-def.trycloudflare.com', 443)
    assert ns['parse_server_target']('rekrutacja.mojadomena.ts.net') == ('public_https', 'rekrutacja.mojadomena.ts.net', 443)
    assert ns['validate_public_url']('https://My-Host.TS.NET/') == 'https://my-host.ts.net'
    assert ns['lan_ipv4_addresses'](['127.0.0.1', 'localhost', '169.254.10.2', '192.168.1.25', '10.0.0.5']) == ['192.168.1.25', '10.0.0.5']
    # Rzeczywista sieć LAN (192.168.x) musi mieć priorytet nad wirtualnymi mostkami Hyper-V/WSL (172.16-31.x.1).
    assert ns['lan_ipv4_addresses'](['172.23.176.1', '192.168.0.200', '127.0.0.1']) == ['192.168.0.200', '172.23.176.1']

    # Wzorzec URL szybkiego tunelu musi dopasowywać poprawne tunele i odrzucać komunikaty błędów API Cloudflare.
    cf_re = ns['_TRYCLOUDFLARE_RE']
    assert cf_re.search('https://my-quick-tunnel-123.trycloudflare.com') is not None
    assert cf_re.search('failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel"') is None

    # Flagi procesu CloudflareTunnel oraz zabezpieczenia TLS serwera Cheroot muszą pozostać obecne w kodzie.
    assert '--no-chunked-encoding' in source
    assert 'OP_IGNORE_UNEXPECTED_EOF' in source
    assert '_doh_record_ready' in source

    for bad in ('http://example.com', 'http://192.168.1.20:58443', 'https://user:pass@example.com', 'https://example.com/path', 'not-a-host'):
        try:
            ns['parse_server_target'](bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'Accepted invalid target: {bad}')


def test_content_and_static_assets():
    """Sprawdza obecność wymaganych zdjęć, opisów źródeł oraz zasobów statycznych portalu WWW."""
    from admissions.content import IMAGES, KRAKOW_PLACES, dashboard_slides, krakow_credits
    credits = krakow_credits()
    for _, places in KRAKOW_PLACES:
        for slug, *_ in places:
            assert (ROOT / 'assets' / 'krakow' / f'{slug}.jpg').is_file(), slug
            assert slug in credits, slug
    for filename in IMAGES:
        assert (ROOT / 'assets' / filename).is_file(), filename
    assert len(dashboard_slides()) >= 4
    assert (ROOT / 'web' / 'static' / 'web' / 'vendor' / 'htmx.min.js').stat().st_size > 20000
    assert (ROOT / 'web' / 'static' / 'web' / 'vendor' / 'alpine.min.js').stat().st_size > 20000
    assert (ROOT / 'web' / 'static' / 'web' / 'css' / 'app.css').stat().st_size > 4000
    assert (ROOT / 'web' / 'static' / 'web' / 'js' / 'maps.js').stat().st_size > 4000


def test_no_manual_json_buttons_in_desktop_gui():
    """Potwierdza brak ręcznych przycisków importu JSON w GUI oraz zachowanie etykiet trybów startowych N05."""
    launcher = (ROOT / 'desktop' / 'launcher.py').read_text(encoding='utf-8')
    pages = (ROOT / 'desktop' / 'pages.py').read_text(encoding='utf-8')
    assert 'Importuj plik połączenia' not in launcher
    assert 'Zapisz profil dla starszego klienta' not in pages
    assert 'Polaczenie-RekrutacjaPK.json' not in pages
    # Etykiety przycisków startowych N05 zachowane dosłownie dla zgodności z launch_smoke.py.
    assert 'Na tym komputerze' in launcher
    assert 'Uruchom serwer dla zespołu' in launcher
    assert 'Połącz z serwerem w sieci' in launcher


def test_templates_balanced_blocks():
    """Weryfikuje zbilansowanie tagów Django, istnienie dziedziczonych szablonów i poprawność wewnętrznych tras."""
    import re
    tpl_root = ROOT / 'web' / 'templates'
    templates = list(tpl_root.rglob('*.html'))
    assert len(templates) >= 25
    open_re = re.compile(r'\{%\s*(if|for|block)\b')
    close_re = re.compile(r'\{%\s*end(if|for|block)\b')
    ref_re = re.compile(r'\{%\s*(?:extends|include)\s+"([^"]+)"')
    for tpl in templates:
        text = tpl.read_text(encoding='utf-8')
        opens = open_re.findall(text)
        closes = close_re.findall(text)
        assert sorted(opens) == sorted(closes), f'Unbalanced Django tags in {tpl.name}: {opens} vs {closes}'
        for ref in ref_re.findall(text):
            assert (tpl_root / ref).is_file(), f'Missing template reference {ref} in {tpl.name}'

    render_re = re.compile(r"render\([^,]+,\s*'([^']+)'")
    for py in (ROOT / 'web').glob('*.py'):
        for ref in render_re.findall(py.read_text(encoding='utf-8')):
            assert (tpl_root / ref).is_file(), f'Missing render template {ref} in {py.name}'

    # Sprawdzenie, że każdy wewnętrzny odnośnik href/action/hx-get odpowiada zadeklarowanej trasie URL.
    urls_text = (ROOT / 'web' / 'urls.py').read_text(encoding='utf-8')
    raw_routes = re.findall(r"path\('([^']*)'", urls_text)
    route_patterns = []
    for route in raw_routes:
        pat = re.sub(r'<int:[^>]+>', r'[0-9]+', route)
        route_patterns.append(re.compile('^/' + pat + '$'))
    link_re = re.compile(r'(?:href|action|hx-get)="(/[^"?#]*)"')
    for tpl in templates:
        for raw_link in link_re.findall(tpl.read_text(encoding='utf-8')):
            if raw_link.startswith(('/assets/', '/static/')) or raw_link == '{{ request.get_full_path }}':
                continue
            path_str = re.sub(r'\{\{[^}]+\}\}', '123', raw_link)
            matched = any(p.match(path_str) for p in route_patterns)
            assert matched, f'Broken internal route {raw_link!r} (-> {path_str!r}) in {tpl.relative_to(tpl_root)}'


if __name__ == '__main__':
    test_proxy_middleware()
    test_networking_parsing()
    test_content_and_static_assets()
    test_no_manual_json_buttons_in_desktop_gui()
    test_templates_balanced_blocks()
    print('ALL STANDALONE CHECKS PASSED')
