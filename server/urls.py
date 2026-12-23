"""Główny routing URL serwera: punkty końcowe REST API, pliki statyczne oraz portal webowy."""
from pathlib import Path
from django.http import FileResponse, Http404
from django.urls import include, path
from admissions import api
from portable import ROOT


_ALLOWED_ASSET_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.ico', '.json', '.svg', '.css', '.js'}


def _serve_from(root, relpath):
    """Bezpiecznie serwuje plik statyczny z katalogu bazowego (ochrona przed path traversal i piaskownica CSP dla SVG)."""
    base = Path(root).resolve()
    target = (base / relpath).resolve()
    if not target.is_relative_to(base) or not target.is_file() or target.suffix.lower() not in _ALLOWED_ASSET_EXTS:
        raise Http404
    response = FileResponse(target.open('rb'))
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'public, max-age=3600'
    if target.suffix.lower() == '.svg':
        response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


def serve_asset(request, relpath):
    return _serve_from(ROOT / 'assets', relpath)


def serve_web_static(request, relpath):
    return _serve_from(ROOT / 'web' / 'static', relpath)


urlpatterns = [
    path('api/health', api.health), path('api/login', api.login),
    path('api/register', api.register), path('api/recover', api.recover),
    path('api/catalog', api.catalog), path('api/thresholds', api.thresholds),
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
