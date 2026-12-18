"""pk-web-client — niezależny mikroserwis klienta webowego (bez dostępu do bazy danych).

Komunikuje się wyłącznie z pk-api-gateway przez HTTP/JSON (/api/* oraz /events/*).
Nie importuje Django ORM ani modeli domeny i nigdy nie otrzymuje poświadczeń bazy danych.
Renderuje responsywne strony HTML w identyfikacji PK dla gości, kandydatów i komisji.
"""
from html import escape
from http import HTTPStatus
from http.cookiejar import DefaultCookiePolicy
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
from urllib.parse import parse_qs

import requests

VERSION = (Path(__file__).resolve().parent / 'VERSION').read_text(encoding='utf-8').strip()
TOKEN_COOKIE = 'pk_session'
CSRF_COOKIE = 'pk_client_csrf'
DEGREE_LABELS = {'I': 'I stopień', 'II': 'II stopień', 'PG': 'Podyplomowe'}
MODE_LABELS = {'S': 'Stacjonarne', 'N': 'Niestacjonarne'}


def _esc(val):
    return escape(str(val or ''), quote=True)


def _safe_url(url, default='#'):
    u = str(url or '').strip()
    if u.startswith(('https://', '/')):
        return u
    return default


def _safe_next(target, default='/pulpit'):
    raw = str(target or '').strip()
    if raw.startswith('/') and not raw.startswith('//') and '\\' not in raw and '\r' not in raw and '\n' not in raw:
        return raw
    return default


class WebClientApp:
    """Samodzielny mikroserwis WSGI (PEP 3333) renderujący Portal Webowy PK na bazie API Gateway."""

    def __init__(self, *, gateway_url=None, tenant_id=None, timeout=15.0):
        self.gateway_url = (gateway_url or os.environ.get('API_GATEWAY_URL', 'http://api-gateway:8080')).rstrip('/')
        self.tenant_id = (tenant_id or os.environ.get('PK_TENANT_ID', 'pk')).strip() or 'pk'
        self.timeout = float(timeout)
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))

    def _cookies(self, environ):
        jar = SimpleCookie()
        raw = environ.get('HTTP_COOKIE', '')
        if raw:
            jar.load(raw)
        return {k: m.value for k, m in jar.items()}

    def _is_secure(self, environ):
        return (
            environ.get('HTTP_X_FORWARDED_PROTO', '').lower() == 'https'
            or environ.get('wsgi.url_scheme', 'http').lower() == 'https'
        )

    def _api(self, method, path, *, token='', payload=None, params=None, req_id=''):
        """Wywołuje punkt końcowy bramy API Gateway z opcjonalnym tokenem Bearer i X-Request-ID."""
        headers = {'Accept': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        if req_id:
            headers['X-Request-ID'] = req_id
        url = self.gateway_url + path
        resp = self.session.request(
            method=method, url=url, headers=headers, json=payload, params=params,
            timeout=self.timeout, allow_redirects=False,
        )
        try:
            data = resp.json()
        except ValueError:
            data = {'detail': resp.text[:300]}
        return resp.status_code, data

    def _send(self, start_response, status_code, body_bytes, content_type, extra_headers=None):
        phrase = HTTPStatus(status_code).phrase
        headers = [
            ('Content-Type', content_type),
            ('Content-Length', str(len(body_bytes))),
            ('X-Client-Service', f'pk-web-client/{VERSION}'),
            ('X-Content-Type-Options', 'nosniff'),
            ('X-Frame-Options', 'DENY'),
            ('Referrer-Policy', 'strict-origin-when-cross-origin'),
            ('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'"),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        start_response(f'{status_code} {phrase}', headers)
        return [body_bytes]

    def _html(self, start_response, title, body_html, *, active='', user=None, csrf='', status_code=200, extra_headers=None, clock_label=''):
        role = (user or {}).get('role', '')
        if role == 'commission':
            primary_nav = [
                ('commission_dash', '/komisja/pulpit', 'Pulpit komisji'),
                ('commission_review', '/komisja/weryfikacja', 'Weryfikacja zgłoszeń'),
                ('commission_offers', '/komisja/kierunki', 'Kierunki i listy'),
                ('commission_ranking', '/komisja/ranking', 'Ranking na żywo'),
                ('timeline', '/harmonogram', 'Harmonogram'),
                ('thresholds', '/progi', 'Progi rekrutacyjne'),
                ('commission_housing', '/komisja/akademiki', 'Akademiki'),
            ]
        elif role == 'candidate':
            primary_nav = [
                ('dashboard', '/pulpit', 'Pulpit'),
                ('catalog', '/kierunki', 'Kierunki studiów'),
                ('apps', '/zgloszenia', 'Moje zgłoszenia'),
                ('timeline', '/harmonogram', 'Harmonogram'),
                ('thresholds', '/progi', 'Progi rekrutacyjne'),
                ('profile', '/profil', 'Mój profil'),
                ('housing', '/akademiki', 'Akademiki'),
                ('notifications', '/powiadomienia', 'Powiadomienia'),
            ]
        else:
            primary_nav = [
                ('catalog', '/kierunki', 'Kierunki studiów'),
                ('timeline', '/harmonogram', 'Harmonogram'),
                ('thresholds', '/progi', 'Progi rekrutacyjne'),
            ]
        discover_nav = [
            ('discover', '/', 'Odkryj PK'),
            ('lecturers', '/wykladowcy', 'Poznaj wykładowców'),
            ('campus', '/zycie-na-pk', 'Życie na PK'),
            ('krakow', '/krakow', 'Poznaj Kraków'),
        ]
        nav_primary = ''.join(
            f'<a class="nav-link{" active" if k == active else ""}" href="{href}">{_esc(lbl)}</a>'
            for k, href, lbl in primary_nav
        )
        nav_discover = ''.join(
            f'<a class="nav-link{" active" if k == active else ""}" href="{href}">{_esc(lbl)}</a>'
            for k, href, lbl in discover_nav
        )
        if user:
            uname = _esc(f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or user.get('email', ''))
            role_lbl = _esc(user.get('role_label', ''))
            top_auth = (
                f'<a class="chip chip-muted" href="/bezpieczenstwo" title="Ustawienia bezpieczeństwa i 2FA">{uname} · {role_lbl}</a>'
                f'<form method="post" action="/wyloguj" style="display:inline;margin:0;">'
                f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
                f'<button type="submit" class="btn btn-secondary btn-sm">Wyloguj</button></form>'
            )
        else:
            top_auth = (
                '<a class="btn btn-secondary btn-sm" href="/rejestracja">Załóż konto</a>'
                '<a class="btn btn-sm" href="/logowanie">Zaloguj się</a>'
            )
        top_left = (
            f'<span class="chip" style="background:#eef4fc;color:#003571;">Czas naboru: {_esc(clock_label)}</span>'
            if clock_label
            else '<span class="chip" style="background:#eef4fc;color:#003571;">Rekrutacja PK · Portal webowy</span>'
        )

        page = f"""<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{_esc(title)} · Rekrutacja PK</title>
  <link rel="stylesheet" href="/static/web/css/app.css">
</head>
<body>
<div class="app-shell">
  <aside class="sidebar">
    <a class="brand" href="/">
      <img src="/assets/pk.png" alt="PK" style="width:40px;height:40px;object-fit:contain;background:#fff;border-radius:8px;padding:4px;">
      <div><div style="font-weight:700;color:#fff;">Politechnika</div><div style="font-size:12px;color:#b8cfe9;">Krakowska</div></div>
    </a>
    <nav class="nav-group">
      <div class="nav-heading">REKRUTACJA</div>
      {nav_primary}
    </nav>
    <nav class="nav-group">
      <div class="nav-heading">POZNAJ UCZELNIĘ</div>
      {nav_discover}
    </nav>
    <div style="margin-top:auto;padding:12px;font-size:11px;color:#8faad0;">
      Portal kliencki · v{_esc(VERSION)} · {_esc(self.tenant_id)}
    </div>
  </aside>
  <div class="main-col">
    <header class="topbar" style="display:flex;align-items:center;justify-content:space-between;padding:10px 24px;background:#fff;border-bottom:1px solid #e1e8f2;">
      {top_left}
      <div style="display:flex;align-items:center;gap:10px;">{top_auth}</div>
    </header>
    <main class="page-content" style="padding:24px;max-width:1240px;width:100%;margin:0 auto;">
      {body_html}
    </main>
  </div>
</div>
</body>
</html>"""
        hdrs = list(extra_headers or [])
        if user:
            hdrs.append(('Cache-Control', 'no-store'))
        return self._send(start_response, status_code, page.encode('utf-8'), 'text/html; charset=utf-8', hdrs)

    def _redirect(self, start_response, location, extra_headers=None):
        hdrs = [('Location', location), ('Cache-Control', 'no-store')]
        if extra_headers:
            hdrs.extend(extra_headers)
        return self._send(start_response, 302, b'', 'text/plain; charset=utf-8', hdrs)

    def _read_form(self, environ):
        try:
            length = int(environ.get('CONTENT_LENGTH') or 0)
        except ValueError:
            length = 0
        raw = environ['wsgi.input'].read(min(max(length, 0), 256 * 1024)).decode('utf-8', errors='replace')
        return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def _current_user(self, token, req_id=''):
        if not token:
            return None, None
        code, ws = self._api('GET', '/api/workspace', token=token, req_id=req_id)
        if code == 200 and isinstance(ws, dict) and ws.get('user'):
            return ws['user'], ws
        return None, None

    def _cookie_header(self, name, value, *, secure=False, httponly=True, max_age=14400):
        parts = [f'{name}={value}', 'Path=/', 'SameSite=Lax', f'Max-Age={max_age}']
        if httponly:
            parts.append('HttpOnly')
        if secure:
            parts.append('Secure')
        return ('Set-Cookie', '; '.join(parts))

    def __call__(self, environ, start_response):
        method = environ.get('REQUEST_METHOD', 'GET').upper()
        path = environ.get('PATH_INFO', '/') or '/'
        query = {k: v[0] for k, v in parse_qs(environ.get('QUERY_STRING', '')).items()}
        req_id = environ.get('HTTP_X_REQUEST_ID', '')
        cookies = self._cookies(environ)
        token = cookies.get(TOKEN_COOKIE, '')
        csrf = cookies.get(CSRF_COOKIE, '')
        extra_hdrs = []
        if not csrf:
            csrf = secrets.token_urlsafe(24)
            extra_hdrs.append(self._cookie_header(CSRF_COOKIE, csrf, secure=self._is_secure(environ), httponly=False))

        if path == '/client/health':
            payload = {
                'ready': True,
                'service': 'pk-web-client',
                'version': VERSION,
                'tenant_id': self.tenant_id,
                'db_access': False,
                'gateway_url': self.gateway_url,
            }
            return self._send(start_response, 200, json.dumps(payload).encode('utf-8'), 'application/json; charset=utf-8')

        if path in ('/', '/odkryj'):
            user, _ = self._current_user(token, req_id)
            code, ed = self._api('GET', '/api/editorial', req_id=req_id)
            if code != 200:
                return self._html(start_response, 'Odkryj PK', '<div class="card"><h1>Portal chwilowo niedostępny</h1></div>',
                                  active='discover', user=user, csrf=csrf, status_code=503, extra_headers=extra_hdrs)
            disc = ed.get('discover') or {}
            hero = disc.get('hero') or {}
            links = disc.get('links') or {}
            cards_html = ''.join(
                f'<div class="card" style="margin-bottom:0;"><h3 class="card-title">{_esc(c["title"])}</h3>'
                f'<p class="card-subtitle">{_esc(c["description"])}</p>'
                f'<a class="btn btn-secondary btn-sm" href="{_esc(_safe_url(c["url"]))}" target="_blank" rel="noopener noreferrer">{_esc(c["action"])} ↗</a></div>'
                for c in (disc.get('cards') or [])
            )
            body = (
                f'<section class="hero"><div class="hero-bg" style="background-image:url(\'{_esc(_safe_url(hero.get("image_url"), "/assets/kampus-pk.jpg"))}\');"></div>'
                f'<div class="hero-overlay"></div><div class="hero-content">'
                f'<h1>{_esc(hero.get("title", "Odkryj PK"))}</h1>'
                f'<p>{_esc(hero.get("subtitle", ""))}</p>'
                f'<div class="btn-row"><a class="btn btn-secondary" href="/kierunki">Przeglądaj kierunki →</a>'
                f'<a class="btn btn-secondary" href="/wykladowcy">Poznaj wykładowców</a></div></div></section>'
                f'<div class="card" style="margin-top:16px;"><h2 class="card-title">Zaplanuj studia</h2><div class="btn-row">'
                f'<a class="btn btn-secondary" href="{_esc(_safe_url(links.get("informator_url")))}" target="_blank" rel="noopener noreferrer">Informator PK ↗</a>'
                f'<a class="btn btn-secondary" href="{_esc(_safe_url(links.get("syllabus_url")))}" target="_blank" rel="noopener noreferrer">Programy i sylabusy ↗</a>'
                f'<a class="btn btn-secondary" href="{_esc(_safe_url(links.get("pg_source")))}" target="_blank" rel="noopener noreferrer">Studia podyplomowe ↗</a>'
                f'</div></div><div class="grid-2" style="margin-top:16px;">{cards_html}</div>'
            )
            return self._html(start_response, 'Odkryj PK', body, active='discover', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path == '/kierunki':
            user, _ = self._current_user(token, req_id)
            code, offers = self._api('GET', '/api/catalog', req_id=req_id)
            if code != 200 or not isinstance(offers, list):
                return self._html(start_response, 'Kierunki', '<div class="card"><p>Nie udało się wczytać katalogu z API Gateway.</p></div>',
                                  active='catalog', user=user, csrf=csrf, status_code=503, extra_headers=extra_hdrs)
            q = query.get('q', '').strip()
            deg = query.get('degree', '').strip()
            mode = query.get('mode', '').strip()
            fac = query.get('faculty', '').strip()
            filtered = [
                o for o in offers
                if (not q or q.casefold() in (o['name'] + ' ' + o['faculty'] + ' ' + o['faculty_name']).casefold())
                and (not deg or o['degree'] == deg)
                and (not mode or o['mode'] == mode)
                and (not fac or o['faculty'] == fac or fac in (o.get('partners') or []))
            ]
            cards = ''.join(
                f'<article class="prog-card" style="border-top:4px solid {_esc(o["color"])};"><div class="prog-body">'
                f'<div class="btn-row"><span class="chip">{_esc(o["faculty"])}</span>'
                f'<span class="chip chip-muted">{_esc(o["degree_label"])} · {_esc(o["mode_label"])}</span></div>'
                f'<h3 class="prog-name">{_esc(o["name"])}</h3>'
                f'<p class="prog-desc">{_esc(o["description"])}</p>'
                f'<div style="font-size:12px;color:#55667C;margin-bottom:10px;">Limit: {_esc(o["capacity"])} · Min.: {_esc(o["minimum"])}'
                + (f' · Czesne: {_esc(o["tuition_per_semester"])} zł/sem.' if o.get('tuition_per_semester') else ' · Bezpłatne')
                + f'</div><a class="btn btn-secondary btn-sm" href="/kierunki/{int(o["id"])}">Poznaj kierunek →</a></div></article>'
                for o in filtered
            )
            deg_opts = ''.join(
                f'<option value="{k}"{" selected" if deg == k else ""}>{lbl}</option>'
                for k, lbl in [('', 'Wszystkie stopnie'), *DEGREE_LABELS.items()]
            )
            mode_opts = ''.join(
                f'<option value="{k}"{" selected" if mode == k else ""}>{lbl}</option>'
                for k, lbl in [('', 'Każdy tryb'), *MODE_LABELS.items()]
            )
            body = (
                f'<h1>Kierunki studiów</h1><p class="page-desc">Dane pobierane na żywo przez API Gateway (wariantów: {len(filtered)}).</p>'
                f'<form method="get" action="/kierunki" class="card" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">'
                f'<input name="q" value="{_esc(q)}" placeholder="Szukaj kierunku…" style="flex:2;min-width:180px;">'
                f'<select name="degree">{deg_opts}</select><select name="mode">{mode_opts}</select>'
                f'<button type="submit" class="btn btn-sm">Filtruj</button></form>'
                f'<div class="grid-2">{cards or "<div class=card>Brak kierunków spełniających kryteria.</div>"}</div>'
            )
            return self._html(start_response, 'Kierunki studiów', body, active='catalog', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path.startswith('/kierunki/') and path.split('/')[-1].isdigit():
            offer_id = int(path.split('/')[-1])
            user, _ = self._current_user(token, req_id)
            code, offers = self._api('GET', '/api/catalog', req_id=req_id)
            offer = next((o for o in (offers if isinstance(offers, list) else []) if o['id'] == offer_id), None)
            if code != 200 or not offer:
                return self._html(start_response, 'Nie znaleziono', '<div class="card"><h1>Nie znaleziono oferty</h1><a class="btn btn-secondary" href="/kierunki">← Katalog</a></div>',
                                  active='catalog', user=user, csrf=csrf, status_code=404, extra_headers=extra_hdrs)
            story = offer.get('story') or {}
            apply_box = ''
            if user and user.get('role') == 'candidate' and offer.get('open'):
                apply_box = (
                    f'<form method="post" action="/zgloszenia/utworz/{offer_id}">'
                    f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
                    f'<button type="submit" class="btn">Utwórz zgłoszenie na tę ofertę →</button></form>'
                )
            elif not user:
                apply_box = '<a class="btn" href="/logowanie">Zaloguj się, aby złożyć zgłoszenie</a>'
            tuition_txt = f"{_esc(offer['tuition_per_semester'])} zł / semestr" if offer.get('tuition_per_semester') else 'Bezpłatne'
            body = (
                f'<div style="margin-bottom:12px;"><a class="btn btn-secondary btn-sm" href="/kierunki">← Wróć do katalogu</a></div>'
                f'<section class="hero" style="min-height:190px;"><div class="hero-bg" style="background-image:url(\'{_esc(_safe_url(offer.get("image_url"), "/assets/kampus-pk.jpg"))}\');"></div>'
                f'<div class="hero-overlay"></div><div class="hero-content"><h1>{_esc(offer["name"])}</h1>'
                f'<p>{_esc(offer["faculty_name"])} · {_esc(offer["degree_label"])} · {_esc(offer["mode_label"])}</p></div></section>'
                f'<div class="grid-2" style="margin-top:16px;">'
                f'<div class="card"><h2 class="card-title">Parametry oferty</h2>'
                f'<p>{_esc(offer["description"])}</p>'
                f'<p><strong>Limit:</strong> {_esc(offer["capacity"])} · <strong>Minimum:</strong> {_esc(offer["minimum"])} · <strong>Opłata:</strong> {_esc(offer["fee"])} zł · <strong>Czesne:</strong> {tuition_txt}</p>'
                f'{apply_box}</div>'
                f'<div class="card"><h2 class="card-title">O kierunku</h2>'
                f'<p>{_esc(story.get("lead", ""))}</p>'
                f'<p><strong>Przykładowy projekt:</strong> {_esc(story.get("project", "—"))}</p>'
                f'<p><strong>Kariera:</strong> {_esc(story.get("career", "—"))}</p></div></div>'
            )
            return self._html(start_response, offer['name'], body, active='catalog', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path == '/progi':
            user, _ = self._current_user(token, req_id)
            code, rows = self._api('GET', '/api/thresholds', req_id=req_id)
            table_rows = ''.join(
                f'<tr><td>{_esc(r["name"])}</td><td>{_esc(r["faculty"])}</td><td>{_esc(r["degree_label"])}</td>'
                f'<td>{_esc(r["mode_label"])}</td><td>{_esc(", ".join(str(x) for x in (r.get("rounds") or ["-"])))}</td></tr>'
                for r in (rows if isinstance(rows, list) else [])
            )
            body = (
                '<h1>Progi rekrutacyjne</h1><div class="card"><table class="data-table"><thead>'
                '<tr><th>Kierunek</th><th>Wydział</th><th>Stopień</th><th>Tryb</th><th>Progi tur</th></tr></thead>'
                f'<tbody>{table_rows}</tbody></table></div>'
            )
            return self._html(start_response, 'Progi rekrutacyjne', body, active='thresholds', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path == '/wykladowcy':
            user, _ = self._current_user(token, req_id)
            code, data = self._api('GET', '/api/lecturers', req_id=req_id)
            people = (data or {}).get('people') if isinstance(data, dict) else []
            cards = ''.join(
                f'<div class="card" style="margin-bottom:0;">'
                + (f'<img src="{_esc(_safe_url(p["photo_url"]))}" alt="{_esc(p["name"])}" style="width:56px;height:56px;border-radius:50%;object-fit:cover;margin-bottom:8px;">' if p.get('photo_url') else '')
                + f'<span class="chip">{_esc(p["faculty"])}</span> <span class="chip chip-muted">{_esc(p["program"])}</span>'
                f'<h3 class="card-title" style="margin-top:8px;">{_esc(p["name"])}</h3>'
                f'<p class="card-subtitle">{_esc(p["bio"])}</p>'
                f'<div style="font-size:12px;color:#003571;">Tematy: {_esc(", ".join(p.get("themes") or []))}</div></div>'
                for p in (people or [])
            )
            body = f'<h1>Poznaj wykładowców</h1><div class="grid-3">{cards}</div>'
            return self._html(start_response, 'Poznaj wykładowców', body, active='lecturers', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path in ('/zycie-na-pk', '/krakow'):
            user, _ = self._current_user(token, req_id)
            code, ed = self._api('GET', '/api/editorial', req_id=req_id)
            if path == '/zycie-na-pk':
                camp = (ed or {}).get('campus') or {}
                hero = camp.get('hero') or {}
                cards = ''.join(
                    f'<div class="card" style="margin-bottom:0;"><h3 class="card-title">{_esc(c["title"])}</h3>'
                    f'<p class="card-subtitle">{_esc(c["description"])}</p>'
                    f'<a class="btn btn-secondary btn-sm" href="{_esc(_safe_url(c["url"]))}" target="_blank" rel="noopener noreferrer">{_esc(c["action"])} ↗</a></div>'
                    for c in (camp.get('cards') or [])
                )
                body = (
                    f'<section class="hero"><div class="hero-bg" style="background-image:url(\'{_esc(_safe_url(hero.get("image_url"), "/assets/kampus-pk.jpg"))}\');"></div>'
                    f'<div class="hero-overlay"></div><div class="hero-content"><h1>{_esc(hero.get("title", "Życie na PK"))}</h1>'
                    f'<p>{_esc(hero.get("subtitle", ""))}</p></div></section><div class="grid-2" style="margin-top:16px;">{cards}</div>'
                )
                return self._html(start_response, 'Życie na PK', body, active='campus', user=user, csrf=csrf, extra_headers=extra_hdrs)
            krk = (ed or {}).get('krakow') or {}
            hero = krk.get('hero') or {}
            sec_html = []
            for sec in (krk.get('sections') or []):
                places = ''.join(
                    f'<article class="prog-card"><div class="place-thumb"><img src="{_esc(_safe_url(p.get("image_url"), "/assets/krakow/rynek.jpg"))}" alt="{_esc(p["title"])}"></div>'
                    f'<div class="prog-body"><h3 class="prog-name">{_esc(p["title"])}</h3><p class="prog-desc">{_esc(p["description"])}</p>'
                    f'<a class="btn btn-secondary btn-sm" href="{_esc(_safe_url(p["url"]))}" target="_blank" rel="noopener noreferrer">{_esc(p["action"])} ↗</a></div></article>'
                    for p in (sec.get('places') or [])
                )
                sec_html.append(f'<h2 style="margin:20px 0 10px;">{_esc(sec["title"])}</h2><div class="grid-3">{places}</div>')
            body = (
                f'<section class="hero"><div class="hero-bg" style="background-image:url(\'{_esc(_safe_url(hero.get("image_url"), "/assets/krakow/panorama.jpg"))}\');"></div>'
                f'<div class="hero-overlay"></div><div class="hero-content"><h1>{_esc(hero.get("title", "Poznaj Kraków"))}</h1>'
                f'<p>{_esc(hero.get("subtitle", ""))}</p></div></section>{"".join(sec_html)}'
            )
            return self._html(start_response, 'Poznaj Kraków', body, active='krakow', user=user, csrf=csrf, extra_headers=extra_hdrs)

        if path == '/logowanie':
            err = ''
            next_target = query.get('next', '')
            if method == 'POST':
                form = self._read_form(environ)
                next_target = form.get('next', next_target)
                if not form.get('csrf') or form.get('csrf') != csrf:
                    return self._html(start_response, 'Błąd CSRF', '<div class="card"><p>Niepoprawny token CSRF.</p></div>',
                                      csrf=csrf, status_code=403, extra_headers=extra_hdrs)
                code, res = self._api('POST', '/api/login', payload={
                    'email': form.get('email', '').strip(),
                    'password': form.get('password', ''),
                    'code': form.get('code', '').strip(),
                }, req_id=req_id)
                if code == 200 and isinstance(res, dict) and res.get('token'):
                    role = (res.get('user') or {}).get('role')
                    if role == 'admin':
                        err = 'Konta administratorów obsługiwane są wyłącznie w aplikacji desktopowej.'
                    else:
                        hdrs = list(extra_hdrs)
                        hdrs.append(self._cookie_header(TOKEN_COOKIE, res['token'], secure=self._is_secure(environ), httponly=True))
                        default_dest = '/komisja/pulpit' if role == 'commission' else '/pulpit'
                        return self._redirect(start_response, _safe_next(next_target, default_dest), hdrs)
                else:
                    err = str((res or {}).get('detail') or 'Niepoprawny adres e-mail lub hasło.')
            alert = f'<div class="alert alert-danger">{_esc(err)}</div>' if err else ''
            body = (
                f'<div class="card" style="max-width:460px;margin:24px auto;">'
                f'<h1 class="card-title">Logowanie do portalu</h1>{alert}'
                f'<form method="post" action="/logowanie" style="display:flex;flex-direction:column;gap:12px;">'
                f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
                f'<input type="hidden" name="next" value="{_esc(next_target)}">'
                f'<label>E-mail <input type="email" name="email" required></label>'
                f'<label>Hasło <input type="password" name="password" required></label>'
                f'<label>Kod 2FA (opcjonalnie) <input type="text" name="code" maxlength="6"></label>'
                f'<button type="submit" class="btn">Zaloguj się →</button></form>'
                f'<div style="display:flex;justify-content:space-between;margin-top:14px;font-size:13px;">'
                f'<a href="/rejestracja">Załóż konto kandydata</a>'
                f'<a href="/odzyskiwanie">Odzyskaj dostęp kodem</a></div></div>'
            )
            return self._html(start_response, 'Logowanie', body, csrf=csrf, extra_headers=extra_hdrs)

        if path == '/wyloguj' and method == 'POST':
            form = self._read_form(environ)
            if not form.get('csrf') or form.get('csrf') != csrf:
                return self._send(start_response, 403, b'Invalid CSRF token', 'text/plain; charset=utf-8')
            if token:
                self._api('POST', '/api/action', token=token, payload={'action': 'logout'}, req_id=req_id)
            hdrs = list(extra_hdrs)
            hdrs.append(self._cookie_header(TOKEN_COOKIE, '', secure=self._is_secure(environ), httponly=True, max_age=0))
            return self._redirect(start_response, '/logowanie', hdrs)

        if path == '/pulpit':
            user, ws = self._current_user(token, req_id)
            if not user:
                return self._redirect(start_response, '/logowanie', extra_hdrs)
            if user.get('role') == 'commission':
                return self._redirect(start_response, '/komisja/pulpit', extra_hdrs)
            apps = ws.get('applications') or []
            apps_html = ''.join(
                f'<tr><td><a href="/zgloszenia/{int(a["id"])}">{_esc(a["name"])}</a></td><td>{_esc(a["degree"])} · {_esc(a["mode"])}</td>'
                f'<td><span class="chip">{_esc(a["status_label"])}</span></td></tr>'
                if a.get('id') is not None else
                f'<tr><td>{_esc(a["name"])}</td><td>{_esc(a["degree"])} · {_esc(a["mode"])}</td>'
                f'<td><span class="chip">{_esc(a["status_label"])}</span></td></tr>'
                for a in apps[:20]
            )
            ev_code, ev_data = self._api('GET', '/events/recent', token=token, params={'limit': '5'}, req_id=req_id)
            events_list = (ev_data or {}).get('events', []) if ev_code == 200 and isinstance(ev_data, dict) else []
            ev_html = ''.join(
                f'<li style="padding:6px 0;border-bottom:1px solid #eef2f7;"><strong>{_esc(ev["event_type"])}</strong> '
                f'<span style="color:#55667C;font-size:12px;">({_esc(ev["topic"])} · {_esc(ev.get("latency_ms", 0))} ms)</span></li>'
                for ev in events_list
            )
            clock_label = str(((ws or {}).get('campaign') or {}).get('now_label') or '')
            body = (
                f'<h1>Pulpit · {_esc(user["first_name"])} {_esc(user["last_name"])}</h1>'
                f'<div class="btn-row" style="margin-bottom:16px;">'
                f'<a class="btn btn-sm" href="/kierunki">Przeglądaj kierunki</a>'
                f'<a class="btn btn-secondary btn-sm" href="/profil">Mój profil i dokumenty</a>'
                f'<a class="btn btn-secondary btn-sm" href="/zgloszenia">Moje zgłoszenia</a>'
                f'<a class="btn btn-secondary btn-sm" href="/akademiki">Akademiki</a></div>'
                f'<div class="grid-2">'
                f'<div class="card"><h2 class="card-title">Zgłoszenia ({len(apps)})</h2>'
                f'<table class="data-table"><thead><tr><th>Kierunek</th><th>Tryb</th><th>Status</th></tr></thead>'
                f'<tbody>{apps_html or "<tr><td colspan=3>Brak zgłoszeń.</td></tr>"}</tbody></table></div>'
                f'<div class="card"><h2 class="card-title">Strumień zdarzeń Apache Kafka</h2>'
                f'<p class="card-subtitle">Twoje ostatnie zdarzenia przetworzone przez mikroserwis <code>pk-notification-audit</code>.</p>'
                f'<ul style="list-style:none;padding:0;margin:0;">{ev_html or "<li>Brak zarejestrowanych zdarzeń.</li>"}</ul></div></div>'
            )
            return self._html(start_response, 'Pulpit', body, active='dashboard', user=user, csrf=csrf,
                              extra_headers=extra_hdrs, clock_label=clock_label)

        if path.startswith('/zgloszenia/utworz/') and method == 'POST':
            form = self._read_form(environ)
            if not form.get('csrf') or form.get('csrf') != csrf:
                return self._send(start_response, 403, b'Invalid CSRF token', 'text/plain; charset=utf-8')
            oid = path.split('/')[-1]
            if token and oid.isdigit():
                self._api('POST', '/api/action', token=token, payload={'action': 'create_application', 'offer_id': int(oid)}, req_id=req_id)
            return self._redirect(start_response, '/pulpit', extra_hdrs)

        return self._html(start_response, '404', '<div class="card"><h1>404 — Nie znaleziono strony</h1><a class="btn btn-secondary" href="/">Strona główna</a></div>',
                          csrf=csrf, status_code=404, extra_headers=extra_hdrs)


def create_app(**kwargs):
    """Fabryka instancji aplikacji WSGI dla klienta webowego pk-web-client."""
    return WebClientApp(**kwargs)
