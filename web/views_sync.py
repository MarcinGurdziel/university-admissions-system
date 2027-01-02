"""Punkt końcowy synchronizacji w tle portalu webowego (odpytywany co 5 sekund przez HTMX).

Sprawdza bez przeładowywania całej strony, czy pojawiły się nowe powiadomienia dla
kandydata lub zmiany w naborze istotne dla komisji. Jeśli dane się nie zmieniły,
zwraca pustą odpowiedź HTTP 204; w przeciwnym razie aktualizuje licznik i wyświetla
nieinwazyjne powiadomienie (toast) z linkiem z modułu ``web/notification_links.py``.
"""
from django.http import HttpResponse
from django.shortcuts import redirect, render
from admissions import api as api_views
from .auth import web_view
from .notification_links import notice_link


@web_view(roles=('candidate', 'commission'))
def sync_view(request):
    """Zwraca HTTP 204 przy braku zmian lub lekki fragment HTMX aktualizujący licznik i powiadomienie toast (N08)."""
    # Bezpośrednie wejście przeglądarki na /sync (poza HTMX) przekierowuje na właściwy pulpit zamiast surowego fragmentu.
    if request.headers.get('HX-Request') != 'true' and (
        request.headers.get('Sec-Fetch-Mode') == 'navigate'
        or 'text/html' in request.headers.get('Accept', '')
    ):
        return redirect('/komisja/pulpit' if request.web_user.role == 'commission' else '/pulpit')
    current_rev = api_views.workspace_revision()
    client_rev = request.GET.get('rev', '')
    changed = bool(client_rev.isdigit() and int(client_rev) != current_rev)
    role = request.web_user.role
    unread = request.web_user.notifications.filter(read=False).count() if role == 'candidate' else 0
    raw_unread = request.GET.get('unread', '0')
    client_unread = int(raw_unread) if raw_unread.isdigit() else -1
    has_new_unread = role == 'candidate' and unread > max(0, client_unread)
    # Gdy ani rewizja danych, ani liczba nieprzeczytanych powiadomień się nie zmieniły, pomijamy renderowanie.
    if not changed and unread == client_unread:
        return HttpResponse(status=204)
    toast_title, toast_body, toast_href, toast_label = '', '', '', ''
    # Kandydat otrzymuje treść najnowszego powiadomienia i link prosto do właściwej sprawy.
    if has_new_unread:
        latest = (request.web_user.notifications.filter(read=False)
                  .select_related('target_application__offer').order_by('-created_at', '-id').first())
        if latest:
            toast_title = latest.title
            toast_body = latest.message
            toast_href, toast_label = notice_link(latest, request.web_user)
            if not toast_href:
                toast_href, toast_label = '/powiadomienia', 'Zobacz powiadomienia'
    # Komisja widzi dyskretny sygnał o nowych zdarzeniach w naborze z przyciskiem odświeżenia widoku.
    elif changed and role == 'commission':
        toast_title = 'Nowe zmiany w naborze'
        toast_body = 'Na serwerze pojawiły się nowe zgłoszenia lub zaktualizowany stan naboru.'
        toast_label = 'Pokaż zmiany'
    return render(request, 'web/partials/sync_banner.html', {
        'changed': changed,
        'current_rev': current_rev,
        'unread': unread,
        'has_new_unread': has_new_unread,
        'role': role,
        'toast_title': toast_title,
        'toast_body': toast_body,
        'toast_href': toast_href,
        'toast_label': toast_label,
    })
