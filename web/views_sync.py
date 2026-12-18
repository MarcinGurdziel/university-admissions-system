"""Lekki punkt końcowy odpytywania HTMX co 5 sekund realizujący nieinwazyjną synchronizację stanu (N08)."""
from django.http import HttpResponse
from django.shortcuts import render
from admissions import api as api_views
from .auth import web_view


@web_view(roles=('candidate', 'commission'))
def sync_view(request):
    """Zwraca HTTP 204 przy braku zmian lub fragment banera synchronizacji po zmianie rewizji bądź liczby powiadomień."""
    current_rev = api_views.workspace_revision()
    client_rev = request.GET.get('rev', '')
    changed = bool(client_rev.isdigit() and int(client_rev) != current_rev)
    unread = request.web_user.notifications.filter(read=False).count() if request.web_user.role == 'candidate' else 0
    raw_unread = request.GET.get('unread', '0')
    client_unread = int(raw_unread) if raw_unread.isdigit() else -1
    if not changed and unread == client_unread:
        return HttpResponse(status=204)
    return render(request, 'web/partials/sync_banner.html', {
        'changed': changed,
        'unread': unread,
        'role': request.web_user.role,
    })
