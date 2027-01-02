"""Widoki panelu komisji rekrutacyjnej w portalu webowym Rekrutacji PK.

Obsługuje codzienną pracę członków komisji: podgląd statystyk edycji na pulpicie,
kolejkę weryfikacji zgłoszeń, indywidualne i zbiorcze zatwierdzanie dokumentów,
tworzenie i edycję ofert kierunków, publikację list rankingowych, korekty punktacji
oraz podgląd statystyk akademików. Wykorzystuje logikę domenową z modułu ``admissions``.
"""
from hashlib import sha256
import json
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render

from admissions import housing, offers as catalogue, services
from admissions.models import (
    AllowedProfession, AllowedSubject, Application, Faculty, Offer, Publication,
)
from admissions.policies import BONUS_CATALOG
from .auth import redirect_with_flash, safe_redirect_target, selected_campaign, web_view
from .helpers import (
    DEGREES, MODES, catalog_offers, commission_dashboard_insights, error_text,
    faculty_list, filtered_applications, fmt_dt, fmt_km, single_application, status_tone, user_applications,
)


REVIEW_PAGE_SIZE = 50


STATUS_CHOICES = [
    ('', 'Wszystkie statusy'),
    ('submitted', 'Do weryfikacji'),
    ('correction', 'Do uzupełnienia'),
    ('verified', 'Dokumenty zatwierdzone'),
    ('qualified', 'Oczekuje na potwierdzenie miejsca'),
    ('confirmed', 'Miejsce potwierdzone'),
    ('waitlist', 'Lista rezerwowa'),
    ('expired', 'Brak potwierdzenia — termin minął'),
    ('rejected', 'Odrzucone'),
    ('withdrawn', 'Wycofane'),
    ('canceled', 'Kierunek nieuruchomiony'),
]


def _review_filters(query):
    return {'q': query.get('q', '').strip(), 'status': query.get('status', ''), 'mode': query.get('mode', '')}


@web_view(roles=('commission',))
def dashboard_view(request):
    """Pulpit komisji prezentujący zagregowane wskaźniki edycji, gotowość publikacji i top kierunki."""
    campaign = selected_campaign(request)
    offers = catalog_offers(campaign)
    insights = commission_dashboard_insights(campaign, offers)
    ready_to_publish = sum(1 for o in offers if o['publication_phase'] == 'ready')
    launched_count = sum(1 for o in offers if o['state'] == 'launched')
    can_create_offer = bool(campaign and not campaign.closed and any(
        r.number == 1 and campaign.now() < r.start for r in campaign.rounds.all()
    ))
    return render(request, 'web/commission/dashboard.html', {
        'active_nav': 'commission_dashboard',
        'insights': insights,
        'ready_to_publish': ready_to_publish,
        'launched_count': launched_count,
        'total_offers': len(offers),
        'can_create_offer': can_create_offer,
    })


@web_view(roles=('commission',))
def review_queue_view(request):
    """Kolejka weryfikacji zgłoszeń z filtrowaniem i częściowym odświeżaniem tabeli przez HTMX."""
    campaign = selected_campaign(request)
    filters = _review_filters(request.GET)
    queue = (
        filtered_applications(request.web_user, campaign, **filters)
        .select_related('candidate', 'offer__program', 'round')
        .only('status', 'input_snapshot', 'candidate__first_name', 'candidate__last_name', 'candidate__email',
              'offer__program__name', 'offer__degree', 'offer__mode', 'round__number')
    )
    page = Paginator(queue, REVIEW_PAGE_SIZE).get_page(request.GET.get('page'))
    ctx = {
        'active_nav': 'commission_review',
        'apps': [{
            'id': app.id,
            'candidate': f"{app.input_snapshot.get('first_name', app.candidate.first_name)} "
                         f"{app.input_snapshot.get('last_name', app.candidate.last_name)}",
            'email': app.candidate.email,
            'name': app.offer.program.name,
            'degree': app.offer.degree,
            'mode': app.offer.get_mode_display(),
            'round': app.round.number,
            'status': app.status,
            'status_label': app.get_status_display(),
            'tone': status_tone(app.status),
        } for app in page],
        'page': page,
        'show_all_pending': page.has_other_pages() and filters['status'] in ('', Application.Status.SUBMITTED),
        'status_choices': STATUS_CHOICES,
        'modes': MODES,
        'filters': filters,
        'queue_query': request.GET.urlencode(),
    }
    if request.headers.get('HX-Request') == 'true':
        return render(request, 'web/commission/partials/review_table.html', ctx)
    return render(request, 'web/commission/review.html', ctx)


@web_view(roles=('commission',))
def application_review_view(request, app_id):
    """Indywidualna weryfikacja zgłoszenia (opłata, zdjęcie, portfolio, punkty dodatkowe) z kontrolą wersji."""
    user = request.web_user
    queue_query = request.GET.get('queue', '')
    detail_url = request.path
    if queue_query:
        detail_url += '?' + urlencode({'queue': queue_query})
    app_obj = Application.objects.select_related('offer__campaign', 'offer__program__faculty', 'round').filter(pk=app_id).first()
    if not app_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono zgłoszenia', 'message': 'Wskazane zgłoszenie nie istnieje.'}, status=404)
    # Szkice robocze są widoczne wyłącznie dla kandydata aż do formalnego złożenia wniosku.
    if app_obj.status == 'draft':
        return render(request, 'web/error.html', {
            'title': 'Zgłoszenie w trakcie edycji',
            'message': 'Ten szkic nie został jeszcze złożony przez kandydata do komisji rekrutacyjnej.',
        }, status=403)

    if request.method == 'POST':
        op = request.POST.get('op', '')
        try:
            # Przekazujemy oczekiwaną rewizję i ID zdjęcia, aby wykluczyć decyzję podjętą na nieaktualnych danych.
            expected_rev = int(request.POST.get('expected_revision', '0') or 0) or None
            photo_raw = request.POST.get('expected_photo_id', '').strip()
            expected_photo = int(photo_raw) if photo_raw.isdigit() else None
            if op == 'approve_photo':
                services.approve_photo(user, app_id, True, expected_rev, expected_photo)
                return redirect_with_flash(detail_url, 'Zaakceptowano zdjęcie kandydata.', 'success', request)
            elif op in ('verify', 'correct', 'reject'):
                payment_matches = request.POST.get('payment_matches') == 'on'
                payment_amount = '' if payment_matches else request.POST.get('payment_amount', '').strip().replace(',', '.')
                payload = {
                    'decision': op,
                    'feedback': request.POST.get('feedback', '').strip(),
                    'payment_matches': payment_matches,
                    'payment_amount': payment_amount,
                    'photo_approved': request.POST.get('photo_approved') == 'on',
                    'expected_revision': expected_rev,
                    'expected_photo_id': expected_photo,
                    'portfolio_grade': request.POST.get('portfolio_grade', 'none'),
                    'bonus_category': request.POST.get('bonus_category', ''),
                }
                services.review(user, app_id, payload)
                labels = {
                    'verify': 'Zgłoszenie zostało zatwierdzone.',
                    'correct': 'Zgłoszenie zwrócono kandydatowi do uzupełnienia.',
                    'reject': 'Zgłoszenie zostało odrzucone.',
                }
                return redirect_with_flash(detail_url, labels[op], 'success', request)
        except Exception as exc:
            return redirect_with_flash(detail_url, error_text(exc), 'error', request)

    app_data = single_application(user, app_id)
    offer = catalog_offers(app_obj.offer.campaign, offer_ids=[app_obj.offer_id])[0]
    has_pub = Publication.objects.filter(offer_id=app_obj.offer_id, round_id=app_obj.round_id).exists()
    can_review = (not app_obj.offer.campaign.closed
                  and app_obj.offer.campaign.now() < app_obj.round.end
                  and app_data['status'] in ('submitted', 'correction', 'verified', 'rejected')
                  and not has_pub)

    can_correct = bool(has_pub and app_data['degree'] != 'PG' and app_data['status'] in ('qualified', 'waitlist', 'confirmed'))

    return render(request, 'web/commission/application_review.html', {
        'active_nav': 'commission_review',
        'app': app_data,
        'offer': offer,
        'can_review': can_review,
        'has_pub': has_pub,
        'can_correct': can_correct,
        'bonus_catalog': BONUS_CATALOG,
        'queue_query': queue_query,
        'detail_url': detail_url,
    })


@web_view(roles=('commission',))
def batch_view(request):
    """Dwuetapowe operacje zbiorcze (podgląd dry-run i zatwierdzenie) dla weryfikacji zgłoszeń lub publikacji list."""
    user = request.web_user
    campaign = selected_campaign(request)
    operation = request.POST.get('operation') or request.GET.get('operation') or 'verify'
    raw_ids = request.POST.getlist('ids') or request.GET.getlist('ids')
    ids = sorted({int(x) for x in raw_ids if str(x).isdigit()})

    if operation not in ('verify', 'publish'):
        return redirect_with_flash('/komisja/weryfikacja', 'Nieobsługiwana operacja zbiorcza.', 'error', request)

    # Tryb „zaznacz wszystkie pasujące” podlega twardemu limitowi bezpieczeństwa, aby uniknąć przypadkowych masowych zmian.
    all_pending = operation == 'verify' and request.POST.get('selection') == 'all-filtered'
    if all_pending:
        filters = _review_filters(request.GET)
        limit = services.BATCH_OPERATION_LIMIT
        pending = (filtered_applications(user, campaign, **filters)
                   .filter(status=Application.Status.SUBMITTED).order_by('id'))
        ids = list(pending.values_list('id', flat=True)[:limit + 1])
        if len(ids) > limit:
            target = '/komisja/weryfikacja?' + urlencode(filters)
            return redirect_with_flash(target, f'Zawęź filtry do {limit} zgłoszeń lub zaznacz pozycje na bieżącej stronie.',
                                       'warn', request)

    if operation == 'publish' and not ids:
        offers = catalog_offers(campaign)
        ids = [o['id'] for o in offers if o['publication_phase'] == 'ready']

    if not ids:
        target = '/komisja/kierunki' if operation == 'publish' else '/komisja/weryfikacja'
        return redirect_with_flash(target, 'Brak wybranych lub gotowych pozycji do operacji zbiorczej.', 'info', request)

    selected_apps = user_applications(user, campaign, app_ids=ids, include_preview=False) if operation == 'verify' else []
    target_offer_ids = {a['offer_id'] for a in selected_apps} if operation == 'verify' else ids
    offers = catalog_offers(campaign, offer_ids=target_offer_ids)
    offers_by_id = {o['id']: o for o in offers}
    need_photo = any(a['photo'] and not a['photo_approved'] for a in selected_apps)
    need_portfolio = any(offers_by_id.get(a['offer_id'], {}).get('portfolio_required') for a in selected_apps)

    payment_matches = request.POST.get('payment_matches') == 'on'
    photo_approved = request.POST.get('photo_approved') == 'on'
    portfolio_checked = request.POST.get('portfolio_checked') == 'on'
    action_mode = request.POST.get('mode', 'preview')

    payload = {}
    if operation == 'verify':
        payload = {
            'payment_matches': payment_matches,
            'photo_approved': photo_approved,
            'portfolio_grade': 'accepted' if portfolio_checked else 'none',
            'expected_revisions': {str(a['id']): a['revision'] for a in selected_apps},
            'expected_photos': {str(a['id']): (a['photo']['id'] if a['photo'] else None) for a in selected_apps},
        }
    else:
        payload = {
            'expected_rounds': {str(o['id']): o['round'] for o in offers if o['id'] in ids and o['round']},
        }

    # Operacja zbiorcza działa dwuetapowo: najpierw symulacja (preview), a dopiero po potwierdzeniu zapis (commit).
    result = None
    error = ''
    committed = False
    if request.method == 'POST' and not all_pending and (operation == 'publish' or payment_matches):
        is_preview = action_mode != 'commit'
        try:
            target_ids = ids
            if not is_preview:
                ready_ids = request.POST.getlist('ready_ids')
                if ready_ids:
                    target_ids = [int(x) for x in ready_ids if str(x).isdigit()]
            result = services.batch_operation(user, operation, target_ids, payload, preview=is_preview)
            committed = not is_preview
        except Exception as exc:
            error = error_text(exc)
    elif operation == 'publish':
        try:
            result = services.batch_operation(user, 'publish', ids, payload, preview=True)
        except Exception as exc:
            error = error_text(exc)

    ready_ids_out = [r['id'] for r in result['results'] if r['ok']] if result else []
    skipped_count = (len(result['results']) - result['success']) if result else 0
    return render(request, 'web/commission/batch.html', {
        'active_nav': 'commission_offers' if operation == 'publish' else 'commission_review',
        'operation': operation,
        'ids': ids,
        'selected_count': len(ids),
        'need_photo': need_photo,
        'need_portfolio': need_portfolio,
        'payment_matches': payment_matches,
        'photo_approved': photo_approved,
        'portfolio_checked': portfolio_checked,
        'result': result,
        'ready_ids': ready_ids_out,
        'skipped_count': skipped_count,
        'committed': committed,
        'error': error,
    })


@web_view(roles=('commission',))
def offers_view(request):
    """Zarządzanie ofertami kierunków i statusem publikacji z filtrowaniem HTMX."""
    campaign = selected_campaign(request)
    offers = catalog_offers(campaign)
    q = request.GET.get('q', '').strip()
    degree = request.GET.get('degree', '')
    mode = request.GET.get('mode', '')
    faculty = request.GET.get('faculty', '')
    filtered = [
        o for o in offers
        if (not q or q.casefold() in (o['name'] + ' ' + o['faculty']).casefold())
        and (not degree or o['degree'] == degree)
        and (not mode or o['mode'] == mode)
        and (not faculty or o['faculty'] == faculty)
    ]
    ready_count = sum(1 for o in offers if o['publication_phase'] == 'ready')
    can_create_offer = bool(campaign and not campaign.closed and any(
        r.number == 1 and campaign.now() < r.start for r in campaign.rounds.all()
    ))
    ctx = {
        'active_nav': 'commission_offers',
        'offers': filtered,
        'ready_count': ready_count,
        'can_create_offer': can_create_offer,
        'faculties': faculty_list(),
        'degrees': DEGREES,
        'modes': MODES,
        'filters': {'q': q, 'degree': degree, 'mode': mode, 'faculty': faculty},
    }
    if request.headers.get('HX-Request') == 'true':
        return render(request, 'web/commission/partials/offers_table.html', ctx)
    return render(request, 'web/commission/offers.html', ctx)


@web_view(roles=('commission',))
def create_offer_view(request):
    """Formularz dodawania nowej oferty kierunku studiów przed rozpoczęciem pierwszej tury naboru."""
    campaign = selected_campaign(request)
    all_subjects = sorted(set(AllowedSubject.objects.values_list('subject', flat=True)))
    all_professions = sorted(set(AllowedProfession.objects.values_list('name', flat=True)))
    error = ''
    if request.method == 'POST':
        try:
            payload = {
                'campaign_id': campaign.id,
                'faculty_id': int(request.POST.get('faculty_id', '0')),
                'name': request.POST.get('name', '').strip(),
                'description': request.POST.get('description', '').strip(),
                'degree': request.POST.get('degree', 'I'),
                'mode': request.POST.get('mode', 'S'),
                'capacity': request.POST.get('capacity', '30').strip(),
                'minimum': request.POST.get('minimum', '20').strip(),
                'fee': request.POST.get('fee', '85').strip().replace(',', '.'),
                'tuition': request.POST.get('tuition', '').strip().replace(',', '.') or '4500',
                'portfolio_required': request.POST.get('portfolio_required') == 'on',
                'portfolio_bonus': request.POST.get('portfolio_bonus') == 'on',
                'subjects': request.POST.getlist('subjects'),
                'professions': request.POST.getlist('professions'),
            }
            created = catalogue.create_offer(request.web_user, payload)
            return redirect_with_flash('/komisja/kierunki', f'Utworzono ofertę: {created.program.name} ({created.get_degree_display()}, {created.get_mode_display()}).', 'success', request)
        except Exception as exc:
            error = error_text(exc)
    return render(request, 'web/commission/offer_form.html', {
        'active_nav': 'commission_offers',
        'mode_form': 'create',
        'faculties': Faculty.objects.order_by('name'),
        'degrees': DEGREES,
        'modes': MODES,
        'all_subjects': all_subjects,
        'all_professions': all_professions,
        'selected_subjects': [],
        'selected_professions': [],
        'error': error,
    })


@web_view(roles=('commission',))
def edit_offer_view(request, offer_id):
    """Formularz edycji parametrów istniejącej oferty (limit miejsc, minimum, opłaty, przedmioty i kwalifikacje)."""
    offer_obj = Offer.objects.select_related('program__faculty', 'campaign').prefetch_related('allowed_subjects', 'allowed_professions').filter(pk=offer_id).first()
    if not offer_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono oferty', 'message': 'Wskazana oferta nie istnieje.'}, status=404)
    all_subjects = sorted(set(AllowedSubject.objects.values_list('subject', flat=True)))
    all_professions = sorted(set(AllowedProfession.objects.values_list('name', flat=True)))
    error = ''
    if request.method == 'POST':
        try:
            payload = {
                'offer_id': offer_obj.id,
                'capacity': request.POST.get('capacity', '').strip(),
                'minimum': request.POST.get('minimum', '').strip(),
                'fee': request.POST.get('fee', '').strip().replace(',', '.'),
                'tuition': request.POST.get('tuition', '').strip().replace(',', '.'),
                'portfolio_required': request.POST.get('portfolio_required') == 'on',
                'portfolio_bonus': request.POST.get('portfolio_bonus') == 'on',
                'subjects': request.POST.getlist('subjects'),
                'professions': request.POST.getlist('professions'),
            }
            catalogue.configure_offer(request.web_user, payload)
            return redirect_with_flash('/komisja/kierunki', f'Zapisano parametry oferty: {offer_obj.program.name}.', 'success', request)
        except Exception as exc:
            error = error_text(exc)
    return render(request, 'web/commission/offer_form.html', {
        'active_nav': 'commission_offers',
        'mode_form': 'edit',
        'offer': offer_obj,
        'all_subjects': all_subjects,
        'all_professions': all_professions,
        'selected_subjects': list(offer_obj.allowed_subjects.values_list('subject', flat=True)),
        'selected_professions': list(offer_obj.allowed_professions.values_list('name', flat=True)),
        'error': error,
    })


@web_view(roles=('commission',))
def publish_offer_view(request, offer_id):
    """Publikuje listę rankingową dla wybranej oferty w bieżącej turze (wyłącznie żądaniem POST)."""
    if request.method != 'POST':
        return redirect(f'/komisja/ranking/{offer_id}')
    next_url = safe_redirect_target(request, request.POST.get('next'), f'/komisja/ranking/{offer_id}')
    try:
        expected_round = request.POST.get('expected_round', '')
        pub = services.publish(
            request.web_user, offer_id,
            reason=request.POST.get('reason', '').strip(),
            expected_round=int(expected_round) if expected_round.isdigit() else None,
        )
        return redirect_with_flash(next_url, f'Opublikowano listę (wersja {pub.version}, zakwalifikowanych: {pub.qualified_count}).', 'success', request)
    except Exception as exc:
        return redirect_with_flash(next_url, error_text(exc), 'error', request)


@web_view(roles=('commission',))
def publications_view(request, offer_id):
    """Prezentuje archiwalną historię wszystkich opublikowanych wersji list rankingowych dla danego kierunku."""
    offer_obj = Offer.objects.select_related('program__faculty').filter(pk=offer_id).first()
    if not offer_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono oferty', 'message': 'Wskazana oferta nie istnieje.'}, status=404)
    pubs = []
    for pub in Publication.objects.filter(offer_id=offer_id).select_related('round').order_by('-round__number', '-version'):
        entries = [{
            'rank': e.rank,
            'candidate': f'{e.application.candidate.first_name} {e.application.candidate.last_name}',
            'score': str(e.score) if e.score is not None else None,
            'decision': e.decision,
        } for e in pub.entries.select_related('application__candidate').order_by('rank', 'id')]
        pubs.append({
            'id': pub.id, 'round': pub.round.number, 'version': pub.version,
            'published_fmt': fmt_dt(pub.published_at), 'reason': pub.reason,
            'qualified_count': pub.qualified_count, 'overflow': pub.overflow,
            'entries': entries,
        })
    return render(request, 'web/commission/publications.html', {
        'active_nav': 'commission_offers',
        'offer': offer_obj,
        'publications': pubs,
    })


@web_view(roles=('commission',))
def ranking_list_view(request):
    """Zestawienie ofert posortowane według liczby zgłoszeń z filtrowaniem HTMX i przejściem do rankingu na żywo."""
    campaign = selected_campaign(request)
    offers = catalog_offers(campaign)
    insights = commission_dashboard_insights(campaign, offers)
    q = request.GET.get('q', '').strip()
    faculty = request.GET.get('faculty', '')
    degree = request.GET.get('degree', '')
    mode = request.GET.get('mode', '')
    by_offer = insights['by_offer']
    filtered = sorted(
        (dict(o, total_apps=by_offer.get(o['id'], 0)) for o in offers
         if (not q or q.casefold() in o['name'].casefold())
         and (not faculty or o['faculty'] == faculty)
         and (not degree or o['degree'] == degree)
         and (not mode or o['mode'] == mode)),
        key=lambda o: (-o['total_apps'], o['name'], o['degree'], o['mode']),
    )
    ctx = {
        'active_nav': 'commission_ranking',
        'offers': filtered,
        'insights': insights,
        'faculties': faculty_list(),
        'degrees': DEGREES,
        'modes': MODES,
        'filters': {'q': q, 'faculty': faculty, 'degree': degree, 'mode': mode},
    }
    if request.headers.get('HX-Request') == 'true':
        return render(request, 'web/commission/partials/ranking_list.html', ctx)
    return render(request, 'web/commission/ranking.html', ctx)


@web_view(roles=('commission',))
def ranking_live_view(request, offer_id):
    """Podgląd rankingu na żywo dla wskazanej oferty z obsługą częściowego odświeżania HTMX."""
    offer_obj = Offer.objects.select_related('program__faculty', 'campaign').filter(pk=offer_id).first()
    if not offer_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono oferty', 'message': 'Wskazana oferta nie istnieje.'}, status=404)
    preview = services.ranking_preview(request.web_user, offer_id)
    for row in preview['rows']:
        row['submitted_fmt'] = fmt_dt(row['submitted_at'])
        row['can_correct'] = bool(preview['published_version'] and offer_obj.degree != 'PG'
                                  and row['status'] in ('qualified', 'waitlist', 'confirmed'))
    # Skrót zawartości podglądu pozwala pominąć ponowne renderowanie (HTTP 204), gdy kolejność i wyniki się nie zmieniły.
    version = sha256(json.dumps(preview, sort_keys=True, default=str).encode()).hexdigest()[:20]
    ctx = {
        'active_nav': 'commission_ranking',
        'offer': offer_obj,
        'preview': preview,
        'ranking_version': version,
    }
    if request.GET.get('partial') == '1' or request.headers.get('HX-Request') == 'true':
        if request.GET.get('version') == version:
            return HttpResponse(status=204)
        return render(request, 'web/commission/partials/ranking_live_panel.html', ctx)
    return render(request, 'web/commission/ranking_live.html', ctx)


@web_view(roles=('commission',))
def correction_view(request, app_id):
    """Korekta punktacji opublikowanego zgłoszenia i publikacja zaktualizowanej wersji listy rankingowej."""
    app_obj = Application.objects.select_related('offer__program__faculty', 'candidate', 'round').filter(pk=app_id).first()
    if not app_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono zgłoszenia', 'message': 'Wskazane zgłoszenie nie istnieje.'}, status=404)
    # Szkice robocze są widoczne wyłącznie dla kandydata aż do formalnego złożenia wniosku.
    if app_obj.status == 'draft':
        return render(request, 'web/error.html', {'title': 'Brak dostępu', 'message': 'Nieprzesłany szkic zgłoszenia jest prywatny dla kandydata.'}, status=403)
    keys = ['M', 'P1', 'P2'] if app_obj.offer.degree == 'I' else ['average'] if app_obj.offer.degree == 'II' else []
    error = ''
    if request.method == 'POST':
        try:
            reason = request.POST.get('reason', '').strip()
            correction = {'application_id': app_obj.id}
            for k in keys:
                val = request.POST.get(k, '').strip().replace(',', '.')
                if val != '':
                    correction[k] = val
            pub = services.publish(request.web_user, app_obj.offer_id, reason=reason, correction=correction)
            return redirect_with_flash(f'/komisja/ranking/{app_obj.offer_id}', f'Opublikowano skorygowaną listę (wersja {pub.version}).', 'success', request)
        except Exception as exc:
            error = error_text(exc)
    fields = [(k, 'Średnia I stopnia' if k == 'average' else k, app_obj.input_snapshot.get(k, '')) for k in keys]
    return render(request, 'web/commission/correction.html', {
        'active_nav': 'commission_ranking',
        'app': app_obj,
        'fields': fields,
        'error': error,
    })


@web_view(roles=('commission',))
def housing_stats_view(request):
    """Wyświetla zbiorcze statystyki wniosków o akademiki, obłożenie domów studenckich oraz próg odległości."""
    campaign = selected_campaign(request)
    data = housing.housing_workspace(request.web_user, campaign)
    counts = data.get('counts', {})
    per_dorm = data.get('per_dorm', {})
    dorms = [dict(d, allocated=per_dorm.get(d['code'], 0)) for d in data['dorms']]
    min_dist = data.get('min_distance')
    return render(request, 'web/commission/housing.html', {
        'active_nav': 'commission_housing',
        'housing': data,
        'counts': {
            'total': sum(counts.values()),
            'pending': counts.get('pending', 0),
            'awarded': counts.get('awarded', 0),
            'reserve': counts.get('reserve', 0),
            'ineligible': counts.get('ineligible', 0),
            'withdrawn': counts.get('withdrawn', 0),
        },
        'dorms': dorms,
        'min_distance_fmt': fmt_km(min_dist) if min_dist is not None else '—',
        'min_distance_num': float(min_dist) if min_dist is not None else None,
        'ends_at_fmt': fmt_dt(data['ends_at']),
    })
