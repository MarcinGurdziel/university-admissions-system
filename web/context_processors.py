"""Dostarcza wspólne dane szablonowe dla wszystkich pełnych stron portalu webowego.

Wstrzykuje do każdego widoku informacje o zalogowanym użytkowniku, aktualnej edycji
rekrutacji, menu bocznym dopasowanym do roli, liczbie nieprzeczytanych powiadomień
oraz komunikatach flash. Jest rejestrowany w konfiguracji szablonów Django.
"""
from admissions import api as api_views
from admissions.models import Campaign
from admissions.version import VERSION
from .auth import attach_web_user, consume_flash, selected_campaign
from .helpers import FACULTY_COLORS, fmt_dt, nav_for_role, nav_sections_for_role


def portal(request):
    """Buduje globalny kontekst nawigacji i edycji; pomija ciężkie zapytania przy żądaniach częściowych HTMX."""
    # Fragmenty HTMX nie renderują paska bocznego ani nagłówka, więc nie potrzebują globalnych zapytań do bazy.
    if request.headers.get('HX-Request') == 'true':
        return {}
    user = attach_web_user(request)
    role = user.role if user else 'guest'
    campaign = selected_campaign(request)
    campaigns = list(Campaign.objects.order_by('-start', '-id').values('id', 'name', 'closed'))
    unread = user.notifications.filter(read=False).count() if user and role == 'candidate' else 0
    return {
        'web_user': user,
        'web_role': role,
        'campaign': campaign,
        'campaign_now_fmt': fmt_dt(campaign.now()) if campaign else '—',
        'campaigns': campaigns,
        'has_multiple_campaigns': len(campaigns) > 1,
        'nav_items': nav_for_role(role, unread),
        'nav_sections': nav_sections_for_role(role, unread),
        'unread_count': unread,
        'workspace_revision': api_views.workspace_revision(),
        'flash': consume_flash(request),
        'faculty_ribbon': FACULTY_COLORS,
        'app_version': VERSION,
        'demo_mode': bool(campaign and campaign.demo_clock is not None),
    }
