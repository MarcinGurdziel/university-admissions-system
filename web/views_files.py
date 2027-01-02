"""Bezpieczne pobieranie prywatnych dokumentów, zdjęć profilowych oraz eksportów CSV w portalu.

Każdy plik serwowany przez ten moduł przechodzi kontrolę uprawnień (właściciel lub
uprawniona komisja), ma wyłączone buforowanie w przeglądarce oraz zapisuje ślad w dzienniku
audytu z modułu ``admissions``. Dzięki temu pliki kandydatów nigdy nie są dostępne publicznie.
"""
from pathlib import Path
from urllib.parse import quote
from django.http import FileResponse, Http404, HttpResponse
from admissions import api as api_views, services
from django.shortcuts import get_object_or_404
from admissions.models import Application, Document, Offer, ProfileDocument, ProfilePhoto
from .auth import selected_campaign, web_view


def _file_response(file_field, filename, *, inline=False):
    """Buduje odpowiedź FileResponse z bezpiecznym nagłówkiem Content-Disposition, nosniff i wyłączonym cache."""
    clean = api_views.clean_filename(filename)
    ext = Path(clean).suffix.lower()
    mime = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}.get(ext, 'application/octet-stream')
    response = FileResponse(file_field.open('rb'), content_type=mime)
    # Podgląd w przeglądarce (inline) dopuszczamy tylko dla bezpiecznych formatów PDF/PNG/JPEG; resztę pobieramy jako załącznik.
    disposition = 'inline' if inline and ext in ('.pdf', '.png', '.jpg', '.jpeg') else 'attachment'
    ascii_fallback = clean.encode('ascii', 'ignore').decode('ascii').replace('"', '').replace(';', '').strip() or ('plik' + ext)
    response['Content-Disposition'] = f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(clean)}'
    response['X-Content-Type-Options'] = 'nosniff'
    response['X-Frame-Options'] = 'DENY'
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['Pragma'] = 'no-cache'
    return response


@web_view(roles=('candidate', 'commission'))
def profile_photo_file(request, photo_id):
    """Udostępnia zdjęcie profilowe właścicielowi lub komisji (tylko przy złożonym zgłoszeniu) z zapisem audytu."""
    photo = ProfilePhoto.objects.filter(pk=photo_id).first()
    if not photo:
        raise Http404
    user = request.web_user
    if user.id != photo.user_id:
        if user.role != 'commission':
            return HttpResponse('Brak dostępu.', status=403)
        if not Application.objects.filter(candidate_id=photo.user_id).exclude(status='draft').exists():
            return HttpResponse('Zdjęcie jest dostępne przy złożonym zgłoszeniu.', status=403)
    services.audit(user, 'document.downloaded', photo.user_id, profile_photo=photo.id)
    return _file_response(photo.file, photo.original_name, inline=request.GET.get('download') != '1')


@web_view(roles=('candidate',))
def profile_document_file(request, document_id):
    """Udostępnia prywatny dokument zapisany w profilu wyłącznie jego właścicielowi, z wpisem do audytu."""
    doc = ProfileDocument.objects.filter(pk=document_id).first()
    if not doc:
        raise Http404
    if doc.user_id != request.web_user.id:
        return HttpResponse('Dokument jest dostępny w profilu właściciela.', status=403)
    services.audit(request.web_user, 'document.downloaded', doc.user_id, profile_document=doc.id)
    return _file_response(doc.file, doc.original_name, inline=request.GET.get('download') != '1')


@web_view(roles=('candidate', 'commission'))
def application_document_file(request, document_id):
    """Udostępnia dokument zgłoszenia z weryfikacją własności (kandydat) lub uprawnień komisji i wpisem audytu."""
    doc = Document.objects.select_related('application').filter(pk=document_id).first()
    if not doc:
        raise Http404
    if request.web_user.role == 'candidate' and doc.application.candidate_id != request.web_user.id:
        return HttpResponse('Nie masz dostępu do tego dokumentu.', status=403)
    if request.web_user.role != 'candidate' and doc.application.status == 'draft':
        return HttpResponse('Dokumenty roboczego szkicu są dostępne dla komisji dopiero po złożeniu zgłoszenia.', status=403)
    services.audit(request.web_user, 'document.downloaded', doc.application.public_id, document=doc.id)
    return _file_response(doc.file, doc.original_name, inline=request.GET.get('download') != '1')


@web_view(roles=('commission',))
def commission_export_csv(request, offer_id=None):
    """Eksportuje listę przyjętych kandydatów do pliku CSV (UTF-8 z BOM, ochrona przed CSV injection)."""
    campaign = selected_campaign(request)
    if offer_id is not None:
        campaign = get_object_or_404(Offer.objects.select_related('campaign'), pk=offer_id).campaign
    return api_views.enrollment_csv(request.web_user, campaign, offer_id)
