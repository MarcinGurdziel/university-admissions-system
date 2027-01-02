"""Główna mapa adresów URL (routing) serwera Django w systemie Rekrutacja PK.

Łączy wszystkie punkty końcowe REST API (`/api/*` z modułu `admissions.api`), bezpieczne
udostępnianie zasobów graficznych i plików statycznych (`/assets/*`, `/static/*`) z obsługą
kompresji gzip oraz wszystkie widoki portalu webowego (`web.urls`). Wskazywany przez
`ROOT_URLCONF` w `server/settings.py`.
"""
from functools import lru_cache
import gzip
from io import BytesIO
from pathlib import Path
from stat import S_ISREG

from django.http import FileResponse, Http404
from django.urls import include, path
from django.utils.cache import get_conditional_response
from django.utils.http import parse_header_parameters

from admissions import api
from portable import ROOT


_ALLOWED_ASSET_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.ico', '.json', '.svg', '.css', '.js'}
_COMPRESSIBLE_ASSET_EXTS = {'.json', '.svg', '.css', '.js'}


@lru_cache(maxsize=24)
def _compressed_asset(path, _etag):
    """Przechowuje gotową warstwę gzip dla bieżącej wersji publicznego pliku."""
    return gzip.compress(path.read_bytes(), compresslevel=5, mtime=0)


def _accepts_gzip(request):
    for entry in request.headers.get('Accept-Encoding', '').split(','):
        coding, params = parse_header_parameters(entry)
        if coding.strip().lower() == 'gzip':
            try:
                return 0 < float(params.get('q', '1')) <= 1
            except ValueError:
                return False
    return False


def _serve_from(request, root, relpath):
    """Bezpiecznie serwuje plik statyczny z katalogu bazowego (ochrona przed path traversal i piaskownica CSP dla SVG)."""
    # Weryfikacja ścieżki: blokada wychodzenia poza dozwolony katalog (path traversal) i nieznanych rozszerzeń.
    base = Path(root).resolve()
    target = (base / relpath).resolve()
    suffix = target.suffix.lower()
    if not target.is_relative_to(base) or suffix not in _ALLOWED_ASSET_EXTS:
        raise Http404
    try:
        stat = target.stat()
    except OSError as error:
        raise Http404 from error
    if not S_ISREG(stat.st_mode):
        raise Http404

    # Obsługa zapytań warunkowych (ETag / 304 Not Modified) oraz izolacja CSP dla plików SVG.
    etag = f'W/"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    compressible = suffix in _COMPRESSIBLE_ASSET_EXTS and stat.st_size >= 200
    headers = {'ETag': etag, 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'public, max-age=3600'}
    if compressible:
        headers['Vary'] = 'Accept-Encoding'
    if suffix == '.svg':
        headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    response = get_conditional_response(request, etag=etag)
    if response is not None:
        if response.status_code == 304:
            for name, value in headers.items():
                response[name] = value
        return response

    try:
        if compressible and _accepts_gzip(request):
            payload = _compressed_asset(target, etag)
            if len(payload) < stat.st_size:
                headers['Content-Encoding'] = 'gzip'
                return FileResponse(BytesIO(payload), filename=target.name, headers=headers)
        response = FileResponse(target.open('rb'), headers=headers)
    except OSError as error:
        raise Http404 from error
    return response


def serve_asset(request, relpath):
    """Udostępnia publiczny zasób graficzny lub dokument z katalogu `assets/`."""
    return _serve_from(request, ROOT / 'assets', relpath)


def serve_web_static(request, relpath):
    """Udostępnia plik statyczny portalu webowego (CSS, JS, ikony) z katalogu `web/static/`."""
    return _serve_from(request, ROOT / 'web' / 'static', relpath)


# Zestawienie tras serwera: REST API rekrutacji, pliki statyczne oraz podpięty portal webowy.
urlpatterns = [
    path('api/health', api.health), path('api/login', api.login),
    path('api/register', api.register), path('api/recover', api.recover),
    path('api/catalog', api.catalog), path('api/thresholds', api.thresholds),
    path('api/catalog/<int:offer_id>/related', api.related_catalog_offers),
    path('api/lecturers', api.lecturers), path('api/editorial', api.editorial_content),
    path('api/editorial/media', api.upload_editorial_media),
    path('api/editorial/media/<str:filename>', api.serve_editorial_media),
    path('api/workspace', api.workspace), path('api/state', api.state), path('api/action', api.action),
    path('api/users', api.users_list),
    path('api/users/<int:user_id>/applications', api.user_applications),
    path('api/upload/<int:application_id>', api.upload),
    path('api/profile/photo', api.upload_profile_photo),
    path('api/profile/photo/<int:photo_id>', api.download_profile_photo),
    path('api/profile/document', api.upload_profile_document),
    path('api/profile/document/<int:document_id>', api.download_profile_document),
    path('api/profile/locate', api.locate_residence),
    path('api/document/<int:document_id>', api.download), path('api/export', api.export),
    path('api/publications/<int:offer_id>', api.publications),
    path('api/ranking/<int:offer_id>', api.ranking),
    path('api/history/<int:application_id>', api.history), path('api/backup', api.backup),
    path('assets/<path:relpath>', serve_asset),
    path('static/<path:relpath>', serve_web_static),
    path('', include('web.urls')),
]
