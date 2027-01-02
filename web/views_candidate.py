"""Widoki panelu kandydata w portalu webowym Rekrutacji PK.

Obsługuje wszystkie czynności kandydata w trakcie naboru: pulpit z najbliższymi zadaniami,
uzupełnianie profilu (dane osobowe, adres z geokodowaniem, wyniki matur i załączniki),
składanie i obsługę zgłoszeń, ślubowanie, podgląd legitymacji, wnioski o akademik oraz
powiadomienia. Korzysta z logiki biznesowej modułu ``admissions`` oraz wspólnych helperów z ``web``.
"""
from html import escape
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from rest_framework.exceptions import ValidationError

from admissions import api as api_views, editorial, housing, profiles, services
from admissions.campus import WELCOME_NOTIFICATION, WELCOME_OATH_INSTRUCTION
from admissions.content import BRAND_COLORS
from admissions.domain import RuleError, number, valid_higher_diploma_title
from admissions.identity import demo_pesel
from admissions.models import (
    AcademicAverage, AllowedProfession, AllowedSubject, Application, Campaign,
    CandidateContact, CandidateIdentity, Diploma, Document, ExamResult,
    ProfileDocument, ProfilePhoto, Residence, User,
)
from admissions.offers import related_offers
from admissions.policies import OATH_TEXT
from .auth import redirect_with_flash, safe_redirect_target, selected_campaign, web_view
from .helpers import (
    candidate_profile_context, catalog_offers, error_text, fmt_dt, fmt_km,
    single_application, user_applications,
)
from .notification_links import notice_link


@web_view(roles=('candidate',))
def dashboard_view(request):
    """Pulpit kandydata z priorytetowymi zadaniami, terminami tur, stanem akademika i linkami startowymi."""
    user = request.web_user
    campaign = selected_campaign(request)
    apps = user_applications(user, campaign, include_preview=False)
    housing_request = campaign.housing_requests.filter(candidate=user).only('status').first() if campaign else None

    # Dobieramy najważniejszą akcję dla kandydata na pulpicie (od najpilniejszej: ślubowanie, decyzja/poprawka, oczekiwanie).
    pending = next((a for a in apps if a.get('can_oath')), None)
    pending = pending or next((a for a in apps if a['status'] in ('qualified', 'correction', 'draft')), None)
    pending = pending or next((a for a in apps if a['status'] in ('confirmed', 'submitted', 'verified')), None)
    pending = pending or next((a for a in apps if a['needs_next_steps']), None)

    need_profile = not (pending and pending['status'] == 'confirmed') and (
        not profiles.profile_complete(user) or not ProfilePhoto.objects.filter(user=user).exists()
    )
    confirmed_ids = {a['offer_id'] for a in apps if a['degree'] in ('I', 'II') and a['status'] == 'confirmed'}
    confirmed_offers = catalog_offers(campaign, offer_ids=confirmed_ids) if confirmed_ids else []
    starting = next((o for o in confirmed_offers if o.get('launch_ready')), None)

    next_deadline = None
    if campaign and not campaign.closed:
        now = campaign.now()
        ends = sorted(r.application_end for r in campaign.rounds.all() if r.application_end > now)
        if ends:
            next_deadline = fmt_dt(ends[0])

    # Zamieniamy na klikalne linki wyłącznie znane, zaufane adresy uczelni z białej listy (ochrona przed XSS/phishingiem).
    ed_links = editorial.get_links()
    camp_links = editorial.get_campus()['links']
    dept_plans = ed_links['department_plans']
    return render(request, 'web/candidate/dashboard.html', {
        'active_nav': 'dashboard',
        'pending': pending,
        'need_profile': need_profile,
        'starting': starting,
        'starting_plan_url': dept_plans.get(starting['faculty']) if starting else None,
        'next_deadline': next_deadline,
        'housing_published': bool(campaign and campaign.closed),
        'housing_request': housing_request,
        'slides': editorial.get_slides(),
        'brand_colors': BRAND_COLORS,
        'links': {
            'accounts': ed_links['accounts'], 'adapciak': ed_links['adapciak'],
            'delta': ed_links['delta'], 'schedules': ed_links['schedules'],
            'spotify': ed_links['podcast_spotify'], 'youtube': ed_links['podcast'],
            'facebook': ed_links['facebook'], 'instagram': ed_links['instagram'],
            'pk_media': ed_links['pk_media'], 'radio': ed_links['radio'],
            'campus_map': camp_links['campus_map'], 'library': ed_links['library_url'],
        },
        'apps_count': len(apps),
    })


@web_view(roles=('candidate',))
def profile_view(request):
    """Edycja profilu kandydata: dane osobowe, adres z geokodowaniem (Geoportal), dyplom, średnia i wyniki matur."""
    user = request.web_user
    campaign = selected_campaign(request)
    error = ''
    postal_suggestion = ''
    bound = None
    if request.method == 'POST':
        op = request.POST.get('op', 'save')
        try:
            if op == 'demo_identity':
                if not campaign or campaign.demo_clock is None:
                    raise DjangoValidationError('Dane demonstracyjne są dostępne wyłącznie w trybie demo.')
                # Zapisujemy profil, dyplom, średnią i matury w jednej transakcji z blokadą konta użytkownika.
                with transaction.atomic():
                    User.objects.select_for_update().get(pk=user.pk)
                    CandidateIdentity.objects.get_or_create(user=user, defaults={'pesel': demo_pesel(user.pk)})
                    CandidateContact.objects.get_or_create(user=user, defaults={'phone': '000000000'})
                    CandidateContact.objects.filter(user=user, phone='').update(phone='000000000')
                    Residence.objects.get_or_create(user=user, defaults=profiles.demo_residence(0))
                    services.audit(user, 'profile.demo_identity', user.id)
                return redirect_with_flash('/profil', 'Uzupełniono demonstracyjne dane osobowe i adres.', 'success', request)

            address_payload = {k: request.POST.get(k, '').strip() for k in profiles.ADDRESS_FIELDS}
            fields = ('first_name', 'last_name', 'phone', 'portfolio_url', 'notification_email', 'diploma', 'average')
            exams = [
                {'level': lvl.strip(), 'subject': subj.strip(), 'value': val.strip().replace(',', '.')}
                for lvl, subj, val in zip(
                    request.POST.getlist('exam_level'), request.POST.getlist('exam_subject'), request.POST.getlist('exam_value'),
                ) if any(value.strip() for value in (lvl, subj, val))
            ]
            bound = {key: request.POST.get(key, '').strip() for key in fields}
            bound.update(address=address_payload, exams=exams)
            address_vals = profiles.address_values(address_payload)
            existing_res = Residence.objects.filter(user=user).first()
            # Geokodowanie uruchamiamy tylko przy ręcznym żądaniu albo zmianie pól adresu wpływających na współrzędne.
            address_needs_geocode = (
                op == 'save_and_locate'
                or not existing_res
                or existing_res.latitude is None
                or any(address_vals[k] != getattr(existing_res, k) for k in profiles.ADDRESS_FIELDS if k != 'apartment')
            )
            coordinates = None
            geocode_soft_error = False
            if address_needs_geocode:
                address_obj = Residence(**address_vals)
                try:
                    coordinates = profiles.geocode(address_obj)
                except profiles.PostalCodeMismatch as mismatch:
                    postal_suggestion = mismatch.postal_code
                    error = (
                        f'Geoportal rozpoznał ten budynek pod kodem pocztowym {mismatch.postal_code}. '
                        'Użyj sugerowanego kodu pocztowego i kliknij ponownie „Zapisz profil”.'
                    )
                except Exception:
                    if op == 'save_and_locate':
                        raise
                    geocode_soft_error = True

            if not postal_suggestion:
                first = request.POST.get('first_name', '').strip()
                last = request.POST.get('last_name', '').strip()
                if not first or not last or max(len(first), len(last)) > 100:
                    raise DjangoValidationError('Uzupełnij imię i nazwisko (do 100 znaków).')
                diploma_title = request.POST.get('diploma', '').strip()
                if len(diploma_title) > 120:
                    raise DjangoValidationError('Tytuł może mieć do 120 znaków.')
                if diploma_title and not valid_higher_diploma_title(diploma_title):
                    raise DjangoValidationError('Podaj tytuł ukończenia studiów co najmniej I stopnia (np. inżynier, licencjat, magister).')
                average_raw = request.POST.get('average', '').strip().replace(',', '.')
                if len(exams) > 15:
                    raise DjangoValidationError('Dodaj maksymalnie 15 wyników.')

                allowed_subjects = set(AllowedSubject.objects.values_list('subject', flat=True)) | {'matematyka'}
                allowed_professions = set(AllowedProfession.objects.values_list('name', flat=True))

                # Zapisujemy profil, dyplom, średnią i matury w jednej transakcji z blokadą konta użytkownika.
                with transaction.atomic():
                    locked = User.objects.select_for_update().get(pk=user.pk)
                    person_payload = {
                        'phone': request.POST.get('phone', '').strip(),
                        'portfolio_url': request.POST.get('portfolio_url', '').strip(),
                        'notification_email': request.POST.get('notification_email', '').strip(),
                        'address': address_payload,
                    }
                    pesel_val = request.POST.get('pesel', '').strip()
                    if pesel_val:
                        person_payload['pesel'] = pesel_val
                    profiles.save_person(locked, person_payload)
                    locked.first_name, locked.last_name = first, last
                    locked.save(update_fields=['first_name', 'last_name'])
                    if diploma_title:
                        Diploma.objects.update_or_create(user=locked, defaults={'title': diploma_title})
                    else:
                        Diploma.objects.filter(user=locked).delete()
                    if average_raw:
                        AcademicAverage.objects.update_or_create(user=locked, defaults={'value': number(average_raw, 2, 5)})
                    else:
                        AcademicAverage.objects.filter(user=locked).delete()
                    locked.exam_results.all().delete()
                    seen_exams = set()
                    for exam in exams:
                        lvl, subj = exam['level'], exam['subject']
                        if lvl not in ('basic', 'extended', 'technical') or subj not in (allowed_professions if lvl == 'technical' else allowed_subjects):
                            raise DjangoValidationError('Niepoprawny przedmiot lub kwalifikacja.')
                        if lvl == 'basic' and subj != 'matematyka':
                            raise DjangoValidationError('Wskaźnik uwzględnia poziom podstawowy tylko z matematyki.')
                        if (lvl, subj) in seen_exams:
                            raise DjangoValidationError(f'Wynik dla przedmiotu „{subj}” na tym poziomie został już wprowadzony.')
                        seen_exams.add((lvl, subj))
                        ExamResult.objects.create(user=locked, level=lvl, subject=subj, value=number(exam['value']))
                    services.audit(locked, 'profile.updated', locked.id)
                    if coordinates is not None:
                        lat, lon = coordinates
                        Residence.objects.filter(user=locked).update(latitude=lat, longitude=lon)
                        services.audit(locked, 'profile.residence_located', locked.id)
                        dist = fmt_km(profiles.distance_km(lat, lon))
                        return redirect_with_flash('/profil', f'Zapisano profil i ustalono położenie ({dist} od kampusu Warszawska).', 'success', request)
                if geocode_soft_error:
                    return redirect_with_flash(
                        '/profil',
                        'Zapisano profil. Nie udało się obecnie połączyć z Geoportalem — położenie ustalisz przy kolejnym zapisie.',
                        'success',
                        request,
                    )
                return redirect_with_flash('/profil', 'Zapisano zmiany w profilu.', 'success', request)
        except Exception as exc:
            error = error_text(exc)

    prof = candidate_profile_context(user)
    prof.update(first_name=user.first_name, last_name=user.last_name)
    if bound is not None:
        if bound['address'] != prof['address']:
            prof.update(located=False, distance=None)
        prof.update(bound)
    exams_json = [{'level': e['level'], 'subject': e['subject'], 'value': str(e['value'])} for e in prof['exams']]
    return render(request, 'web/candidate/profile.html', {
        'active_nav': 'profile',
        'profile': prof,
        'distance_fmt': fmt_km(prof['distance']) if prof['distance'] is not None else '',
        'mail_enabled': settings.PK_MAIL_ENABLED,
        'exams_json': exams_json,
        'error': error,
        'postal_suggestion': postal_suggestion,
    })


@web_view(roles=('candidate',))
def upload_profile_photo_view(request):
    """Zapisuje nowe zdjęcie legitymacyjne w profilu kandydata i wraca na poprzednią stronę."""
    if request.method != 'POST':
        return redirect('/profil')
    next_url = safe_redirect_target(request, request.POST.get('next'), '/profil')
    try:
        api_views.save_profile_photo_upload(request.web_user, request.FILES.get('file'))
        return redirect_with_flash(next_url, 'Zapisano zdjęcie w profilu.', 'success', request)
    except Exception as exc:
        return redirect_with_flash(next_url, error_text(exc), 'error', request)


@web_view(roles=('candidate',))
def upload_profile_document_view(request):
    """Dodaje lub zastępuje dokument w profilu kandydata (np. świadectwo maturalne, dyplom, portfolio)."""
    if request.method != 'POST':
        return redirect('/profil')
    next_url = safe_redirect_target(request, request.POST.get('next'), '/profil')
    try:
        api_views.save_profile_document_upload(request.web_user, request.POST.get('kind', ''), request.FILES.get('file'))
        return redirect_with_flash(next_url, 'Dodano lub zastąpiono dokument w profilu.', 'success', request)
    except Exception as exc:
        return redirect_with_flash(next_url, error_text(exc), 'error', request)


@web_view(roles=('candidate',))
def applications_view(request):
    """Wyświetla listę wszystkich zgłoszeń kandydata złożonych lub rozpoczętych w wybranej edycji."""
    campaign = selected_campaign(request)
    apps = user_applications(request.web_user, campaign)
    offers_by_id = {o['id']: o for o in catalog_offers(campaign, offer_ids={a['offer_id'] for a in apps})} if apps else {}
    for a in apps:
        a['offer'] = offers_by_id.get(a['offer_id'], {})
    return render(request, 'web/candidate/applications.html', {
        'active_nav': 'applications',
        'applications': apps,
    })


@web_view(roles=('candidate',))
def create_application_view(request, offer_id):
    """Tworzy roboczy szkic zgłoszenia na wybraną ofertę kierunku i kieruje kandydata do jego szczegółów."""
    if request.method != 'POST':
        return redirect(f'/kierunki/{offer_id}')
    try:
        with transaction.atomic():
            app = services.create_application(request.web_user, offer_id)
        return redirect_with_flash(f'/zgloszenia/{app.id}', 'Utworzono szkic zgłoszenia. Dodaj potwierdzenie przelewu i wyślij zgłoszenie.', 'success', request)
    except Exception as exc:
        return redirect_with_flash(f'/kierunki/{offer_id}', error_text(exc), 'error', request)


@web_view(roles=('candidate',))
def application_detail_view(request, app_id):
    """Szczegóły zgłoszenia i jego cykl życia: zapis szkicu, opłata, złożenie, decyzje po kwalifikacji oraz ślubowanie."""
    user = request.web_user
    app_obj = Application.objects.select_related('offer__campaign', 'offer__program__faculty', 'round').filter(pk=app_id, candidate=user).first()
    if not app_obj:
        return render(request, 'web/error.html', {'title': 'Nie znaleziono zgłoszenia', 'message': 'Wskazane zgłoszenie nie istnieje lub należy do innego konta.'}, status=404)

    if request.method == 'POST':
        op = request.POST.get('op', '')
        try:
            with transaction.atomic():
                if op == 'save_draft':
                    services.save_draft(user, app_id, {
                        'portfolio_url': request.POST.get('portfolio_url', '').strip(),
                        'bonus_claimed': request.POST.get('bonus_claimed') == 'on',
                    })
                    msg = 'Zapisano szkic zgłoszenia.'
                elif op == 'submit':
                    # Blokujemy z zachowaniem kanonicznej kolejności Campaign -> Offer -> Application, aby wykluczyć TOCTOU i deadlock (F06 / N08).
                    locked_app = services.locked_application(app_id, user)
                    if locked_app.status in ('draft', 'correction'):
                        services.save_draft(user, app_id, {
                            'portfolio_url': request.POST.get('portfolio_url', '').strip(),
                            'bonus_claimed': request.POST.get('bonus_claimed') == 'on',
                        })
                    expected_round = request.POST.get('expected_round', '')
                    services.submit(user, app_id, int(expected_round) if expected_round.isdigit() else None)
                    msg = 'Zgłoszenie zostało złożone do komisji rekrutacyjnej.'
                elif op == 'upload_fee':
                    api_views.save_application_document_upload(user, app_id, 'fee', request.FILES.get('file'))
                    msg = 'Dodano potwierdzenie przelewu do zgłoszenia.'
                elif op in ('confirm', 'withdraw', 'continue'):
                    services.candidate_decision(user, app_id, op)
                    labels = {
                        'confirm': 'Potwierdzono przyjęcie na studia.',
                        'withdraw': 'Zgłoszenie zostało wycofane.',
                        'continue': 'Szkic jest gotowy w nowej turze. Sprawdź aktualne dane z profilu i złóż zgłoszenie.',
                    }
                    msg = labels[op]
                elif op == 'oath':
                    services.take_oath(user, app_id, request.POST.get('accepted') == 'on')
                    msg = 'Gratulacje! Ślubowanie zostało zapisane. Możesz teraz otworzyć podgląd legitymacji.'
                else:
                    raise DjangoValidationError('Nieznana operacja.')
            return redirect_with_flash(f'/zgloszenia/{app_id}', msg, 'success', request)
        except Exception as exc:
            return redirect_with_flash(f'/zgloszenia/{app_id}', error_text(exc), 'error', request)

    offer = catalog_offers(app_obj.offer.campaign, offer_ids=[app_obj.offer_id])[0]
    editable = app_obj.status in ('draft', 'correction') and offer['open']
    app_data = single_application(user, app_id, include_preview=not editable)
    # Dla edytowalnego szkicu przeliczamy symulację punktacji na bieżąco z aktualnego stanu profilu.
    preview_error = ''
    if editable:
        try:
            current_input = services.input_snapshot(app_obj)
            app_data['preview'] = services.calculate(app_obj, profile_input=current_input).explanation
            app_data['input'] = current_input
        except (ValidationError, RuleError) as exc:
            preview_error = error_text(exc)
    next_round = services.next_application_round(app_obj)
    can_continue = bool(next_round and offer['open'] and offer['round'] == next_round.number)
    profile_docs = {doc.kind: doc for doc in profiles.latest_documents(user)}

    has_portfolio_field = offer['portfolio_required'] or offer['portfolio_bonus']
    latest = {}
    for d in app_data['documents']:
        if d['kind'] not in latest:
            latest[d['kind']] = d
    profile_sources = {
        'education': 'education' if app_data['degree'] == 'I' else 'diploma',
        'portfolio': 'portfolio', 'bonus': 'bonus', 'qualification': 'qualification',
    }
    required_rows = [
        ('education', 'Świadectwo maturalne' if app_data['degree'] == 'I' else 'Dyplom studiów', True),
        ('fee', f"Potwierdzenie przelewu ({app_data['fee']} zł)", True),
    ]
    if has_portfolio_field:
        required_rows.append(('portfolio', 'Portfolio' if offer['portfolio_required'] else 'Portfolio (opcjonalne)', offer['portfolio_required']))
    if app_data['bonus_claimed'] or 'bonus' in latest or 'bonus' in profile_docs:
        required_rows.append(('bonus', 'Olimpiada lub inne osiągnięcie', False))

    # Dla szkicu pokazujemy najnowszą wersję dokumentu z profilu, bo zostanie ona skopiowana w momencie wysłania.
    doc_rows = []
    for kind, title, is_required in required_rows:
        attached = latest.get(kind)
        if editable and kind != 'fee':
            source = profile_docs.get(profile_sources[kind])
            if source and (not attached or attached.get('profile_source_id') != source.pk):
                attached = {
                    'id': source.pk, 'kind': kind, 'name': source.original_name,
                    'revision': source.version, 'from_profile': True,
                    'view_url': f'/pliki/profil/{source.pk}',
                }
        if attached and 'view_url' not in attached:
            attached = dict(attached, view_url=f"/pliki/dokument/{attached['id']}")
        doc_rows.append({
            'kind': kind, 'title': title, 'required': is_required,
            'doc': attached, 'profile_kind': profile_sources.get(kind, ''),
        })

    history_rows = [{
        'round': e.publication.round.number, 'version': e.publication.version,
        'reason': e.publication.reason or 'Pierwsza publikacja listy tej tury.',
        'rank': e.rank, 'published_fmt': fmt_dt(e.publication.published_at),
        'decision': e.decision, 'score': str(e.score) if e.score is not None else None,
    } for e in app_obj.ranking_entries.select_related('publication__round').order_by('-publication__published_at')]

    # Zamieniamy na klikalne linki wyłącznie znane, zaufane adresy uczelni z białej listy (ochrona przed XSS/phishingiem).
    ed_links = editorial.get_links()
    dept_plans = ed_links['department_plans']
    return render(request, 'web/candidate/application_detail.html', {
        'active_nav': 'applications',
        'app': app_data,
        'offer': offer,
        'editable': editable,
        'preview_error': preview_error,
        'has_portfolio_field': has_portfolio_field,
        'can_save_draft': editable and (app_data['degree'] == 'I' or has_portfolio_field),
        'can_confirm': (app_obj.status == 'qualified' and offer['state'] == 'open'
                        and not app_data['campaign_closed'] and app_obj.offer.campaign.now() < app_obj.round.end),
        'can_continue': can_continue,
        'next_round': next_round,
        'next_round_start': fmt_dt(next_round.start) if next_round else '',
        'next_round_end': fmt_dt(next_round.application_end) if can_continue else '',
        'can_withdraw': (app_obj.status not in ('withdrawn', 'canceled', 'rejected', 'expired')
                         and not app_data['sworn_at'] and not app_data['campaign_closed']),
        'doc_rows': doc_rows,
        'history_rows': history_rows,
        'alternatives': related_offers(app_obj.offer, user) if app_obj.status != 'confirmed' and not app_obj.sworn_at else [],
        'oath_text': OATH_TEXT,
        'onboarding_links': {
            'plan': dept_plans.get(offer['faculty']) or ed_links['schedules'],
            'has_plan': offer['faculty'] in dept_plans,
            'accounts': ed_links['accounts'], 'delta': ed_links['delta'], 'adapciak': ed_links['adapciak'],
        },
    })


@web_view(roles=('candidate',))
def student_card_view(request, app_id):
    """Wyświetla podgląd elektronicznej legitymacji studenckiej po złożeniu ślubowania przez kandydata."""
    app_obj = Application.objects.select_related('offer__campaign').filter(pk=app_id, candidate=request.web_user).first()
    if not app_obj or not app_obj.sworn_at:
        return redirect_with_flash('/zgloszenia', 'Podgląd legitymacji jest dostępny po złożeniu ślubowania.', 'info', request)
    apps = user_applications(request.web_user, app_obj.offer.campaign)
    app_data = next(a for a in apps if a['id'] == app_id)
    return render(request, 'web/candidate/student_card.html', {
        'active_nav': 'applications',
        'app': app_data,
    })


@web_view(roles=('candidate',))
def housing_view(request):
    """Składanie, zmiana preferencji i wycofywanie wniosku o miejsce w domu studenckim."""
    user = request.web_user
    campaign = selected_campaign(request)
    if request.method == 'POST':
        op = request.POST.get('op', 'apply')
        preferred = request.POST.get('preferred', '').strip()
        try:
            with transaction.atomic():
                housing.change_request(user, campaign.id, preferred, withdraw=(op == 'withdraw'))
            msg = 'Wycofano wniosek o akademik.' if op == 'withdraw' else f'Zapisano preferowany akademik ({preferred}).'
            return redirect_with_flash('/akademiki', msg, 'success', request)
        except Exception as exc:
            return redirect_with_flash('/akademiki', error_text(exc), 'error', request)

    residence = Residence.objects.filter(user=user).first()
    data = housing.housing_workspace(user, campaign, residence)
    req = data['request']
    selected_code = req['allocated']['code'] if (req and req['allocated']) else (req['preferred'] if req else '')
    # Zamieniamy na klikalne linki wyłącznie znane, zaufane adresy uczelni z białej listy (ochrona przed XSS/phishingiem).
    ed_links = editorial.get_links()
    return render(request, 'web/candidate/housing.html', {
        'active_nav': 'housing',
        'housing': data,
        'ends_at_fmt': fmt_dt(data['ends_at']),
        'my_distance_fmt': fmt_km(data['my_distance']) if data['my_distance'] is not None else '',
        'req_distance_fmt': fmt_km(req['distance']) if (req and req.get('distance') is not None) else '',
        'selected_code': selected_code,
        'links': {'url': ed_links['housing_url'], 'fees': ed_links['housing_fees'], 'map': ed_links['housing_map']},
    })


@web_view(roles=('candidate',))
def notifications_view(request):
    """Lista powiadomień kandydata z bezpiecznym linkowaniem zaufanych adresów PK i oznaczaniem jako przeczytane."""
    user = request.web_user
    if request.method == 'POST':
        ident = request.POST.get('notification_id', '')
        if not (ident.isascii() and ident.isdigit() and len(ident) < 19):
            return redirect('web-candidate-notifications')
        notice = get_object_or_404(user.notifications, pk=int(ident))
        with transaction.atomic():
            if user.notifications.filter(pk=notice.pk, read=False).update(read=True):
                services.audit(user, 'notification.read', notice.pk)
        raw_page = request.POST.get('page', '')
        query = f'?page={raw_page}' if raw_page.isascii() and raw_page.isdigit() and len(raw_page) < 10 else ''
        return redirect(f'/powiadomienia{query}#powiadomienie-{notice.pk}')

    # Zamieniamy na klikalne linki wyłącznie znane, zaufane adresy uczelni z białej listy (ochrona przed XSS/phishingiem).
    ed_links = editorial.get_links()
    from admissions import campus as campus_defaults
    trusted = {
        campus_defaults.ACCOUNTS: 'Instrukcja PK', campus_defaults.ADAPCIAK: 'Informacje o Adapciaku',
        campus_defaults.DELTA: 'Delta PK', campus_defaults.HOUSING_URL: 'Osiedle Studenckie',
        campus_defaults.HOUSING_FEES: 'Cennik akademików', campus_defaults.SCHEDULES: 'Informacje dla studentów',
        **{url: 'Plan zajęć wydziału' for url in campus_defaults.DEPARTMENT_PLANS.values()},
        ed_links['accounts']: 'Instrukcja PK', ed_links['adapciak']: 'Informacje o Adapciaku',
        ed_links['delta']: 'Delta PK', ed_links['housing_url']: 'Osiedle Studenckie',
        ed_links['housing_fees']: 'Cennik akademików', ed_links['schedules']: 'Informacje dla studentów',
        **{url: 'Plan zajęć wydziału' for url in ed_links['department_plans'].values()},
    }
    records = user.notifications.select_related('target_application__offer').order_by('-created_at', '-id')
    page = Paginator(records, 25).get_page(request.GET.get('page'))
    items = []
    for n in page:
        text = n.message
        if n.title == WELCOME_NOTIFICATION and WELCOME_OATH_INSTRUCTION not in text:
            text += f' {WELCOME_OATH_INSTRUCTION}'
        if n.title in (WELCOME_NOTIFICATION, 'Wynik wniosku o akademik'):
            rendered = ' '.join(
                f'<a href="{escape(w)}" target="_blank" rel="noopener noreferrer">{escape(trusted[w])} ↗</a>'
                if w in trusted else escape(w) for w in text.split()
            )
        else:
            rendered = escape(text)
        href, label = notice_link(n, user)
        items.append({'id': n.pk, 'title': n.title, 'html': rendered, 'read': n.read,
                      'created_fmt': fmt_dt(n.created_at), 'href': href, 'label': label})
    return render(request, 'web/candidate/notifications.html', {
        'active_nav': 'notifications',
        'notifications': items,
        'notices_page': page,
    })
