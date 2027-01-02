"""Widoki publiczne, informacyjne, logowanie, rejestracja i ustawienia konta w portalu webowym.

Udostępnia gościom i kandydatom katalog kierunków, progi punktowe, harmonogram tur,
prezentację uczelni, wykładowców i Krakowa. Odpowiada też za logowanie (w tym szybkie konta
demo), rejestrację kandydata, odzyskiwanie dostępu, zmianę motywu oraz panel bezpieczeństwa
(zmiana hasła i weryfikacja dwuetapowa TOTP).
"""
import secrets
import time
from urllib.parse import urlsplit
import pyotp
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied, ValidationError

from admissions import accounts, api as api_views, editorial, profiles, services
from admissions.academic_staff import catalog as lecturers_catalog
from admissions.auth import issue_session
from admissions.content import IMAGES, krakow_credits
from admissions.models import Offer, Session, User
from admissions.offers import related_offers
from .auth import (
    CAMPAIGN_COOKIE, WEB_ALLOWED_ROLES, clear_session_cookie, login_rate_limited,
    redirect_with_flash, safe_redirect_target, selected_campaign, set_flash,
    set_session_cookie, web_view,
)
from .helpers import (
    DEGREES, MODES, catalog_offers, demo_accounts, demo_password_value,
    error_text, faculty_list, fmt_dt, group_catalog, make_qr_svg, threshold_data,
)


def _safe_next(request, default):
    return safe_redirect_target(request, request.POST.get('next') or request.GET.get('next'), default)


def _safe_next_for_role(request, role, default):
    """Zwraca bezpieczny adres powrotu dopasowany do roli zalogowanego użytkownika (chroni przed 403 po zmianie konta)."""
    target = _safe_next(request, default)
    path = urlsplit(target).path
    if role == 'candidate' and path.startswith('/komisja'):
        return default
    if role == 'commission' and (
        path in ('/pulpit', '/profil', '/zgloszenia', '/akademiki', '/powiadomienia')
        or path.startswith('/zgloszenia/')
    ):
        return default
    return target


@web_view()
def home(request):
    """Przekierowuje ze strony głównej na pulpit odpowiedni dla roli użytkownika lub na stronę „Odkryj PK”."""
    if request.web_user:
        if request.web_user.role == 'commission':
            return redirect('/komisja/pulpit')
        return redirect('/pulpit')
    return redirect('/odkryj')


@web_view()
def switch_edition(request):
    """Zapisuje w ciasteczku wybraną edycję (rok/kampanię) rekrutacji i wraca na poprzednią stronę."""
    next_url = _safe_next(request, '/')
    if request.method != 'POST':
        return redirect(next_url)
    campaign_id = request.POST.get('campaign_id', '').strip()
    response = redirect(next_url)
    if campaign_id.isdigit():
        response.set_cookie(CAMPAIGN_COOKIE, campaign_id, max_age=86400, httponly=True,
                            samesite='Lax', secure=request.is_secure(), path='/')
    else:
        response.delete_cookie(CAMPAIGN_COOKIE, path='/', samesite='Lax')
    return response


@web_view()
def login_view(request):
    """Logowanie do portalu webowego (w tym szybkie konta demo) z blokadą ról administracyjnych i obsługą TOTP."""
    if request.web_user:
        return redirect('/komisja/pulpit' if request.web_user.role == 'commission' else '/pulpit')
    campaign = selected_campaign(request)
    demo_list = demo_accounts(campaign)
    error = ''
    email_val = ''
    if request.method == 'POST':
        demo_choice = request.POST.get('demo_account', '').strip().lower()
        email_val = demo_choice or request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        code = request.POST.get('code', '').strip()
        if login_rate_limited(request, scope='login', account=email_val):
            error = 'Zbyt wiele prób logowania. Poczekaj minutę i spróbuj ponownie.'
        elif demo_choice:
            # Szybkie logowanie jednym kliknięciem działa wyłącznie w trybie demonstracyjnym i tylko dla kont spoza roli admin.
            allowed_demo = {addr for addr, _ in demo_list}
            if not (campaign and campaign.demo_clock is not None and demo_choice in allowed_demo):
                error = 'Wybrane konto przykładowe nie jest dostępne w tej edycji.'
            else:
                user = User.objects.filter(
                    email=demo_choice, is_demo=True, is_active=True, role__in=WEB_ALLOWED_ROLES
                ).first()
                if not user:
                    error = 'Konto przykładowe nie jest dostępne.'
                else:
                    try:
                        with transaction.atomic():
                            locked = User.objects.select_for_update().get(pk=user.pk)
                            if (not locked.is_active or locked.role not in WEB_ALLOWED_ROLES
                                    or not locked.check_password(demo_password_value())):
                                raise DjangoValidationError('Zaloguj się hasłem do tego konta.')
                            api_views.check_totp(locked, code)
                            token = issue_session(locked)
                        default_dest = '/komisja/pulpit' if locked.role == 'commission' else '/pulpit'
                        response = redirect(_safe_next_for_role(request, locked.role, default_dest))
                        set_session_cookie(response, token, request)
                        return response
                    except Exception as exc:
                        error = error_text(exc)
        else:
            user = authenticate(username=email_val, password=password)
            if not user:
                error = 'Niepoprawny adres e-mail lub hasło.'
            elif user.role == 'admin':
                # Administratorzy zarządzają systemem wyłącznie z poziomu aplikacji desktopowej.
                error = (
                    'Konta administratorów obsługiwane są wyłącznie w aplikacji desktopowej Rekrutacja PK. '
                    'Portal webowy przeznaczony jest dla kandydatów, gości oraz komisji rekrutacyjnej.'
                )
            else:
                try:
                    with transaction.atomic():
                        locked = User.objects.select_for_update().get(pk=user.pk)
                        if not locked.is_active or locked.role not in WEB_ALLOWED_ROLES or locked.password != user.password:
                            raise DjangoValidationError('Niepoprawny adres e-mail lub hasło.')
                        api_views.check_totp(locked, code)
                        token = issue_session(locked)
                    default_dest = '/komisja/pulpit' if locked.role == 'commission' else '/pulpit'
                    response = redirect(_safe_next_for_role(request, locked.role, default_dest))
                    set_session_cookie(response, token, request)
                    return response
                except Exception as exc:
                    error = error_text(exc)
    return render(request, 'web/login.html', {
        'error': error,
        'email': email_val,
        'next': safe_redirect_target(request, request.POST.get('next') or request.GET.get('next', ''), ''),
        'demo_accounts': demo_list,
    })


@web_view()
def register_view(request):
    """Rejestracja konta kandydata wraz z zapisem profilu osobowego i jednorazowym kodem odzyskiwania."""
    if request.web_user:
        return redirect('/pulpit')
    error = ''
    form = {}
    if request.method == 'POST':
        form = {k: request.POST.get(k, '').strip() for k in (
            'first_name', 'last_name', 'email', 'notification_email', 'pesel', 'phone',
            'city', 'street', 'building', 'apartment', 'postal_code',
        )}
        password = request.POST.get('password', '')
        if login_rate_limited(request, scope='register'):
            error = 'Zbyt wiele prób rejestracji. Poczekaj minutę i spróbuj ponownie.'
        else:
            try:
                email = form['email'].lower()
                validate_email(email)
                if len(email) > 150:
                    raise DjangoValidationError('Adres e-mail może mieć najwyżej 150 znaków.')
                first, last = form['first_name'], form['last_name']
                if not first or not last or len(first) > 100 or len(last) > 100:
                    raise DjangoValidationError('Wpisz imię i nazwisko, każde do 100 znaków.')
                with transaction.atomic():
                    user = User(username=email, email=email, first_name=first, last_name=last, role=User.Role.CANDIDATE)
                    validate_password(password, user)
                    recovery = secrets.token_hex(16)
                    user.recovery_hash = make_password(recovery)
                    user.set_password(password)
                    user.save()
                    profiles.save_person(user, {
                        'pesel': form['pesel'], 'phone': form['phone'],
                        'notification_email': form['notification_email'],
                        'address': {k: form[k] for k in profiles.ADDRESS_FIELDS},
                    }, new=True)
                    services.audit(user, 'account.created', user.id)
                    token = issue_session(user)
                response = render(request, 'web/recovery_code.html', {
                    'title': 'Konto zostało utworzone',
                    'recovery_code': recovery,
                    'continue_url': '/pulpit',
                    'continue_label': 'Przejdź do mojego pulpitu →',
                }, status=201)
                return set_session_cookie(response, token, request)
            except Exception as exc:
                error = error_text(exc)
    return render(request, 'web/register.html', {'error': error, 'form': form})


@web_view()
def recover_view(request):
    """Odzyskiwanie dostępu do konta za pomocą kodu odzyskiwania (unieważnia aktywne sesje i resetuje TOTP)."""
    error = ''
    email_val = ''
    if request.method == 'POST':
        email_val = request.POST.get('email', '').strip().lower()
        code = request.POST.get('recovery_code', '').strip()
        password = request.POST.get('password', '')
        if login_rate_limited(request, scope='recover', account=email_val):
            error = 'Zbyt wiele prób odzyskania dostępu. Poczekaj minutę.'
        else:
            try:
                with transaction.atomic():
                    user = User.objects.select_for_update().filter(email=email_val, is_active=True).first()
                    # Zawsze weryfikujemy skrót hasła (nawet dla nieistniejącego adresu), aby nie zdradzać obecności konta czasem odpowiedzi.
                    hashed = user.recovery_hash if user and user.recovery_hash else make_password(secrets.token_hex(16))
                    if not check_password(code, hashed) or not user:
                        raise DjangoValidationError('Adres e-mail lub kod odzyskiwania jest niepoprawny.')
                    if user.role == 'admin':
                        raise DjangoValidationError('Odzyskiwanie konta administratora wykonaj w aplikacji desktopowej.')
                    validate_password(password, user)
                    new_recovery = secrets.token_hex(16)
                    user.set_password(password)
                    user.recovery_hash = make_password(new_recovery)
                    user.totp_secret = user.totp_pending = ''
                    user.totp_last_step = 0
                    user.save()
                    Session.objects.filter(user=user).delete()
                    services.audit(user, 'account.recovered', user.id)
                response = render(request, 'web/recovery_code.html', {
                    'title': 'Hasło zostało zmienione',
                    'recovery_code': new_recovery,
                    'continue_url': '/logowanie',
                    'continue_label': 'Przejdź do logowania →',
                })
                return clear_session_cookie(response)
            except Exception as exc:
                error = error_text(exc)
    return render(request, 'web/recover.html', {'error': error, 'email': email_val})


@web_view()
def logout_view(request):
    """Wylogowanie wyłącznie metodą POST (ochrona przed CSRF logout) z usunięciem sesji i ciasteczka."""
    if request.method != 'POST':
        return redirect('/')
    if request.web_session:
        request.web_session.delete()
    response = redirect('/logowanie')
    clear_session_cookie(response)
    return set_flash(response, 'Wylogowano z portalu.', 'info', request)


@web_view(roles=('candidate', 'commission'))
@require_POST
def theme_view(request):
    """Zapisuje wybrany motyw kolorystyczny (jasny/ciemny) na koncie użytkownika (JSON dla JS lub przekierowanie bez JS)."""
    next_page = safe_redirect_target(request, request.POST.get('next'), '/bezpieczenstwo')
    wants_json = request.headers.get('Accept') == 'application/json'
    try:
        theme = accounts.set_theme(request.web_user, request.POST.get('theme'))
    except (ValidationError, PermissionDenied) as exc:
        if wants_json:
            return JsonResponse({'error': error_text(exc)}, status=exc.status_code)
        return redirect_with_flash(next_page, error_text(exc), 'error', request)
    if wants_json:
        return JsonResponse({'theme': theme})
    return redirect(next_page)


@web_view(roles=('candidate', 'commission'))
def security_view(request):
    """Obsługuje ustawienia bezpieczeństwa konta: zmianę hasła (change_password) oraz konfigurację, aktywację i wyłączanie 2FA (TOTP) z kodem QR SVG."""
    user = request.web_user
    error = ''
    pending_secret = ''
    pending_qr = ''
    new_recovery = ''
    if request.method == 'POST':
        op = request.POST.get('op', '')
        if login_rate_limited(request, scope='security', limit=25, account=user.email, account_limit=20):
            error = 'Zbyt wiele prób zmiany ustawień bezpieczeństwa. Poczekaj minutę i spróbuj ponownie.'
        else:
            try:
                if op == 'change_password':
                    accounts.change_password(
                        user, request.web_session.pk, request.POST.get('current_password'), request.POST.get('new_password'),
                        request.POST.get('confirmation'),
                    )
                    return redirect_with_flash('/bezpieczenstwo', 'Hasło zmienione. Pozostałe sesje zakończono.', 'success', request)
                with transaction.atomic():
                    locked = User.objects.select_for_update().get(pk=user.pk)
                    if not locked.is_active:
                        raise DjangoValidationError('Sesja została zakończona.')
                    if op == 'setup':
                        if locked.totp_secret:
                            raise DjangoValidationError('Weryfikacja dwuetapowa jest już włączona.')
                        locked.totp_pending = pyotp.random_base32()
                        locked.save(update_fields=['totp_pending'])
                        pending_secret = locked.totp_pending
                        uri = pyotp.TOTP(pending_secret).provisioning_uri(locked.email, issuer_name='Rekrutacja PK – projekt')
                        pending_qr = make_qr_svg(uri)
                    elif op == 'enable':
                        code = request.POST.get('code', '').strip()
                        if not locked.totp_pending or not pyotp.TOTP(locked.totp_pending).verify(code, valid_window=0):
                            raise DjangoValidationError('Niepoprawny kod. Zeskanuj kod QR lub dodaj klucz do aplikacji uwierzytelniającej.')
                        new_recovery = secrets.token_hex(16)
                        locked.totp_secret, locked.totp_pending = locked.totp_pending, ''
                        locked.totp_last_step = int(time.time()) // 30
                        locked.recovery_hash = make_password(new_recovery)
                        locked.save()
                        services.audit(locked, 'account.totp_enabled', locked.id)
                        user = locked
                    elif op == 'disable':
                        password = request.POST.get('password', '')
                        code = request.POST.get('code', '').strip()
                        if not locked.check_password(password):
                            raise DjangoValidationError('Podaj poprawne hasło do konta.')
                        if not locked.totp_secret:
                            raise DjangoValidationError('Weryfikacja dwuetapowa nie jest włączona.')
                        api_views.check_totp(locked, code)
                        locked.totp_secret = locked.totp_pending = ''
                        locked.totp_last_step = 0
                        locked.save(update_fields=['totp_secret', 'totp_pending', 'totp_last_step'])
                        Session.objects.filter(user=locked).exclude(pk=request.web_session.pk).delete()
                        services.audit(locked, 'account.totp_disabled', locked.id)
                        return redirect_with_flash('/bezpieczenstwo', 'Wyłączono weryfikację dwuetapową i zakończono pozostałe sesje.', 'success', request)
            except Exception as exc:
                error = error_text(exc)
                if op == 'enable' and user.totp_pending:
                    pending_secret = user.totp_pending
                    uri = pyotp.TOTP(pending_secret).provisioning_uri(user.email, issuer_name='Rekrutacja PK – projekt')
                    pending_qr = make_qr_svg(uri)
    elif user.totp_pending and not user.totp_secret:
        pending_secret = user.totp_pending
        uri = pyotp.TOTP(pending_secret).provisioning_uri(user.email, issuer_name='Rekrutacja PK – projekt')
        pending_qr = make_qr_svg(uri)
    return render(request, 'web/security.html', {
        'active_nav': 'security',
        'totp_enabled': bool(user.totp_secret),
        'pending_secret': pending_secret,
        'pending_qr': pending_qr,
        'new_recovery': new_recovery,
        'error': error,
    })


@web_view()
def discover_view(request):
    """Wyświetla stronę startową „Odkryj PK” z materiałami redakcyjnymi i linkami do informatora oraz sylabusów."""
    disc = editorial.get_discover()
    links = disc['links']
    cards = [(c['title'], c['description'], c['action'], c['url']) for c in disc['cards']]
    return render(request, 'web/discover.html', {
        'active_nav': 'discover',
        'hero': disc['hero'],
        'cards': cards,
        'informator_url': links['informator_url'],
        'syllabus_url': links['syllabus_url'],
        'pg_source': links['pg_source'],
    })


@web_view()
def catalog_view(request):
    """Katalog kierunków studiów grupowany według programu i stopnia z filtrowaniem częściowym przez HTMX."""
    campaign = selected_campaign(request)
    offers = catalog_offers(campaign)
    q = request.GET.get('q', '').strip()
    degree = request.GET.get('degree', '').strip()
    mode = request.GET.get('mode', '').strip()
    faculty = request.GET.get('faculty', '').strip()
    filtered = [
        o for o in offers
        if (not q or q.casefold() in (o['name'] + ' ' + o['faculty'] + ' ' + o['faculty_name']).casefold())
        and (not degree or o['degree'] == degree)
        and (not mode or o['mode'] == mode)
        and (not faculty or o['faculty'] == faculty or faculty in o['partners'])
    ]
    groups = group_catalog(filtered)
    ctx = {
        'active_nav': 'catalog',
        'groups': groups,
        'total_variants': len(filtered),
        'faculties': faculty_list(),
        'degrees': DEGREES,
        'modes': MODES,
        'filters': {'q': q, 'degree': degree, 'mode': mode, 'faculty': faculty},
    }
    if request.headers.get('HX-Request') == 'true':
        return render(request, 'web/partials/catalog_grid.html', ctx)
    return render(request, 'web/catalog.html', ctx)


@web_view()
def offer_detail_view(request, offer_id):
    """Prezentuje kartę wybranej oferty kierunku (zasady punktacji, opłaty, pokrewne kierunki i przycisk aplikowania)."""
    obj = Offer.objects.filter(pk=offer_id).select_related('campaign', 'program').first()
    if not obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono kierunku', 'message': 'Wskazana oferta nie istnieje.'}, status=404)
    siblings = catalog_offers(obj.campaign, program_degree=(obj.program_id, obj.degree))
    offer = next((o for o in siblings if o['id'] == offer_id), None)
    if not offer:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono kierunku', 'message': 'Wskazana oferta nie istnieje.'}, status=404)
    existing_app_id = None
    if request.web_user and request.web_user.role == 'candidate':
        existing = request.web_user.applications.filter(offer_id=offer['id']).first()
        existing_app_id = existing.id if existing else None
    disc_links = editorial.get_discover()['links']
    return render(request, 'web/offer_detail.html', {
        'active_nav': 'catalog',
        'offer': offer,
        'siblings': siblings,
        'existing_app_id': existing_app_id,
        'alternatives': related_offers(obj, request.web_user),
        'informator_url': disc_links['informator_url'],
        'syllabus_url': disc_links['syllabus_url'],
        'fees_url': disc_links['fees_url'],
        'pg_source': disc_links['pg_source'],
    })


@web_view()
def campus_view(request):
    """Wyświetla stronę „Życie na PK” prezentującą kampus, organizacje studenckie oraz inicjatywy uczelniane."""
    camp = editorial.get_campus()
    cards = [(c['title'], c['description'], c['action'], c['url']) for c in camp['cards']]
    return render(request, 'web/campus.html', {
        'active_nav': 'campus',
        'hero': camp['hero'],
        'cards': cards,
        'campus_url': camp['links']['campus_url'],
        'campus_map': camp['links']['campus_map'],
    })


@web_view()
def lecturers_view(request):
    """Wyświetla interaktywną przeglądarkę wykładowców PK pogrupowanych według wydziałów i obszarów badawczych."""
    from .templatetags.pk_icons import faculty_marks_svg_map
    data = lecturers_catalog()
    return render(request, 'web/lecturers.html', {
        'active_nav': 'lecturers',
        'staff_data': data,
        'faculty_marks_svg': faculty_marks_svg_map(),
    })


@web_view()
def krakow_view(request):
    """Wyświetla przewodnik „Poznaj Kraków” z ilustrowanymi sekcjami miejsc oraz przypisami licencyjnymi zdjęć."""
    krk = editorial.get_krakow()
    sections = []
    for sec in krk['sections']:
        items = []
        for p in sec['places']:
            credit = None
            if p.get('credit_author') or p.get('credit_license'):
                credit = {
                    'author': p.get('credit_author', ''),
                    'license': p.get('credit_license', ''),
                    'source': p.get('credit_source', ''),
                    'license_url': p.get('credit_license_url', ''),
                }
            items.append({
                'slug': p['slug'], 'image_url': p['image_url'],
                'title': p['title'], 'description': p['description'],
                'action': p['action'], 'url': p['url'], 'credit': credit,
            })
        sections.append({'title': sec['title'], 'places': items})
    return render(request, 'web/krakow.html', {
        'active_nav': 'krakow',
        'hero': krk['hero'],
        'tourism_url': krk['links']['tourism_url'],
        'city_map_url': krk['links']['city_map_url'],
        'sections': sections,
    })


@web_view()
def thresholds_view(request):
    """Zestawienie progów punktowych z obsługą częściowego przełączania filtrów przez HTMX."""
    campaign = selected_campaign(request)
    degree = request.GET.get('degree', 'I')
    if degree not in ('I', 'II', 'PG'):
        degree = 'I'
    mode = request.GET.get('mode', '')
    if mode not in ('', 'S', 'N'):
        mode = ''
    rows = threshold_data(campaign, degree=degree, mode=mode)
    round_numbers = [1, 2, 3] if degree == 'I' else [1, 2]
    ctx = {
        'active_nav': 'thresholds',
        'rows': rows,
        'degree': degree,
        'mode': mode,
        'degrees': DEGREES,
        'modes': MODES,
        'round_numbers': round_numbers,
    }
    if request.headers.get('HX-Request') == 'true':
        return render(request, 'web/partials/thresholds_table.html', ctx)
    return render(request, 'web/thresholds.html', ctx)


@web_view()
def timeline_view(request):
    """Graficzny harmonogram tur rekrutacji wyliczający procentowe odcinki zapisów, wyników i aktualnego czasu."""
    from django.utils import timezone as dj_tz
    campaign = selected_campaign(request)
    now = campaign.now() if campaign else None
    groups = []
    colors = {'I': ('#0077B6', '#C7E9F9'), 'II': ('#4E7C20', '#E1ECD5'), 'PG': ('#714696', '#E0D6E8')}
    if campaign:
        rounds = list(campaign.rounds.order_by('degree', 'number'))
        for code, label in DEGREES:
            accent, bar_tint = colors[code]
            items = []
            for r in rounds:
                if r.degree != code:
                    continue
                total_sec = max(1.0, (r.end - r.start).total_seconds())
                split = max(18.0, min(82.0, (r.application_end - r.start).total_seconds() / total_sec * 100.0))
                if now >= r.end:
                    phase = 'Zakończona'
                elif now >= r.application_end:
                    phase = 'Wyniki i potwierdzenia'
                elif now >= r.start:
                    phase = 'Zapisy otwarte'
                else:
                    phase = 'Przed nami'
                now_pct = None
                if r.start <= now <= r.end:
                    pct = max(0.0, min(100.0, (now - r.start).total_seconds() / total_sec * 100.0))
                    now_pct = f'{pct:.2f}'
                items.append({
                    'number': r.number,
                    'phase': phase,
                    'start_short': dj_tz.localtime(r.start).strftime('%d.%m, %H:%M'),
                    'cutoff_short': dj_tz.localtime(r.application_end).strftime('%d.%m, %H:%M'),
                    'end_short': dj_tz.localtime(r.end).strftime('%d.%m, %H:%M'),
                    'split_pct': f'{split:.2f}',
                    'confirm_pct': f'{100.0 - split:.2f}',
                    'now_pct': now_pct,
                    'done_start': now >= r.start,
                    'done_cutoff': now >= r.application_end,
                    'done_end': now >= r.end,
                })
            groups.append({'code': code, 'label': label, 'color': accent, 'bar_tint': bar_tint, 'rounds': items})
    return render(request, 'web/timeline.html', {
        'active_nav': 'timeline',
        'groups': groups,
    })
