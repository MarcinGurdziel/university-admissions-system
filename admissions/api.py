"""Warstwa REST API (Django REST Framework) obsługująca aplikację desktopową oraz integracje HTTP.

Ten plik udostępnia wszystkie końcówki HTTP pod `/api/`: logowanie i rejestrację z obsługą 2FA (TOTP),
pobieranie stanu roboczego i katalogu kierunków, wykonywanie akcji biznesowych (`POST /api/action`),
bezpieczne wgrywanie i pobieranie załączników (z usuwaniem metadanych EXIF), eksport przyjętych do CSV
oraz tworzenie kopii zapasowych ZIP. Reguły biznesowe deleguje do modułów `services`, `profiles`,
`housing`, `offers`, `accounts` oraz `editorial`.
"""
import csv
import hashlib
import io
from pathlib import Path
import secrets
import time
from collections import Counter, defaultdict
import pyotp
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import make_password, check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError, ObjectDoesNotExist
from django.core.validators import validate_email
from django.db import transaction, IntegrityError
from django.db.models import Q, F, Max, Count, Prefetch
from django.http import FileResponse, Http404, HttpResponse
from django.utils.dateparse import parse_datetime
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.views import exception_handler as drf_handler
from . import accounts, content, editorial, housing, offers as catalogue, profiles, services
from .auth import LoginThrottle, issue_session
from .domain import RuleError, number, valid_higher_diploma_title
from .identity import demo_pesel
from .models import *
from .policies import BONUS_CATALOG, STATUS_HELP, OATH_TEXT
from .version import INSTITUTION_ID, VERSION


def exception_handler(exc, context):
    """Tłumaczy wyjątki domenowe, walidacji Django, braku rekordu i naruszeń spójności na odpowiedzi DRF."""
    if isinstance(exc, (RuleError, DjangoValidationError)):
        exc = ValidationError(str(exc))
    elif isinstance(exc, ObjectDoesNotExist):
        from rest_framework.exceptions import NotFound
        exc = NotFound('Nie znaleziono wskazanego rekordu.')
    elif isinstance(exc, IntegrityError):
        exc = ValidationError('Operacja narusza spójność danych lub rekord już istnieje. Odśwież widok.')
    return drf_handler(exc, context)


def user_data(user):
    """Zwraca bezpieczny słownik podstawowych danych konta (bez hasła i sekretów 2FA) do odpowiedzi API."""
    return {'id': user.id, 'email': user.email, 'first_name': user.first_name,
            'last_name': user.last_name, 'role': user.role, 'role_label': user.get_role_display(),
            'totp_enabled': bool(user.totp_secret), 'is_active': user.is_active, 'theme': user.theme}


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def health(request):
    """Publiczny punkt diagnostyczny zwracający gotowość serwera, wersję usługi oraz tryb pracy (demo/Kafka)."""
    campaign = services.current_campaign()
    return Response({
        'ready': campaign is not None,
        'service': 'pk-admissions-core',
        'version': VERSION,
        'institution': INSTITUTION_ID,
        'tenant_id': getattr(settings, 'PK_TENANT_ID', 'pk'),
        'kafka_enabled': bool(getattr(settings, 'PK_KAFKA_BOOTSTRAP', '')),
        'demo': bool(campaign and campaign.demo_clock is not None),
        'web_portal': True,
    })


def requested_campaign(request):
    """Odczytuje wybraną edycję rekrutacji z parametru `?campaign_id=` lub zwraca aktualną edycję."""
    value = request.query_params.get('campaign_id')
    if value:
        if not value.isdigit():
            raise ValidationError('Niepoprawna edycja rekrutacji.')
        return Campaign.objects.get(pk=int(value))
    return services.current_campaign()


def check_totp(user, code):
    """Weryfikuje jednorazowy kod TOTP z blokadą ponownego użycia w tym samym 30-sekundowym oknie czasowym."""
    if not user.totp_secret:
        return
    totp = pyotp.TOTP(user.totp_secret)
    current_step = int(time.time()) // 30
    if current_step <= user.totp_last_step or not totp.verify(str(code), valid_window=0):
        raise ValidationError('Podaj aktualny, nieużyty kod z aplikacji uwierzytelniającej.')
    user.totp_last_step = current_step
    user.save(update_fields=['totp_last_step'])


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
@transaction.atomic
def login(request):
    """Uwierzytelnia użytkownika hasłem (i opcjonalnie TOTP) oraz zwraca nowy token sesji Bearer."""
    email = str(request.data.get('email', '')).strip().lower()
    user = authenticate(username=email, password=request.data.get('password', ''))
    if not user:
        raise ValidationError('Niepoprawny adres e-mail lub hasło.')
    if (request.data.get('desktop_admin_only') or request.data.get('client') == 'desktop') and user.role != 'admin':
        raise ValidationError(
            'Aplikacja desktopowa jest przeznaczona wyłącznie dla administratorów. '
            'Kandydaci i komisja rekrutacyjna logują się w portalu webowym w przeglądarce.'
        )
    locked = User.objects.select_for_update().get(pk=user.pk)
    if not locked.is_active or locked.password != user.password:
        raise ValidationError('Niepoprawny adres e-mail lub hasło.')
    user = locked
    check_totp(user, request.data.get('code', ''))
    return Response({'token': issue_session(user), 'user': user_data(user)})


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
@transaction.atomic
def register(request):
    """Rejestruje konto kandydata wraz z profilem osobowym i zwraca jednorazowy kod odzyskiwania."""
    email = str(request.data.get('email', '')).strip().lower()
    validate_email(email)
    if len(email) > 150:
        raise ValidationError('Adres e-mail może mieć najwyżej 150 znaków.')
    password = str(request.data.get('password', ''))
    first, last = str(request.data.get('first_name', '')).strip(), str(request.data.get('last_name', '')).strip()
    if not first or not last or len(first) > 100 or len(last) > 100:
        raise ValidationError('Wpisz imię i nazwisko, każde do 100 znaków.')
    user = User(username=email, email=email, first_name=first, last_name=last, role=User.Role.CANDIDATE)
    validate_password(password, user)
    recovery = secrets.token_hex(16)
    user.recovery_hash = make_password(recovery)
    user.set_password(password)
    user.save()
    profiles.save_person(user,request.data,new=True)
    services.audit(user, 'account.created', user.id)
    return Response({'token': issue_session(user), 'user': user_data(user), 'recovery_code': recovery}, status=201)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
@transaction.atomic
def recover(request):
    """Resetuje hasło kodem odzyskiwania, wyłącza TOTP i unieważnia wszystkie aktywne sesje użytkownika."""
    user = User.objects.select_for_update().filter(
        email=str(request.data.get('email', '')).lower().strip(), is_active=True,
    ).first()
    # Zawsze wykonujemy porównanie skrótu (również dla nieistniejącego konta), aby ograniczyć atak czasowy.
    hashed = user.recovery_hash if user and user.recovery_hash else make_password(secrets.token_hex(16))
    if not check_password(str(request.data.get('recovery_code', '')), hashed) or not user:
        raise ValidationError('Adres e-mail lub kod odzyskiwania jest niepoprawny.')
    password = str(request.data.get('password', ''))
    validate_password(password, user)
    recovery = secrets.token_hex(16)
    user.set_password(password)
    user.recovery_hash = make_password(recovery)
    user.totp_secret = user.totp_pending = ''
    user.totp_last_step = 0
    user.save()
    Session.objects.filter(user=user).delete()
    services.audit(user, 'account.recovered', user.id)
    return Response({'recovery_code': recovery})


def offer_data(offer, application_counts, published, stories=None):
    """Serializuje ofertę kierunku wraz ze statystykami zgłoszeń, statusem publikacji i treścią redakcyjną."""
    current = services.active_round(offer)
    stats = getattr(offer, 'stats', None)
    confirmed = stats.confirmed if stats else 0
    counts = application_counts.get((offer.id, current.id), {}) if current else {}
    in_progress = sum(counts.get(state, 0) for state in ('submitted', 'correction', 'verified', 'qualified'))
    interested = confirmed + in_progress
    threatened = bool(offer.degree in ['I', 'II'] and current and current.number >= 2 and
                      offer.state == 'open' and interested < offer.minimum)
    current_publication = (offer.id, current.id) in published if current else False
    phase, publication_message = services.publication_status(offer, current, counts, current_publication)
    story_map = stories if stories is not None else editorial.get_programme_stories()
    story = story_map.get(offer.program.name)
    default_img = content.FACULTY_IMAGES.get(offer.program.faculty.code, 'kampus-pk.jpg')
    effective_img = (story or {}).get('image') or default_img
    return {'id': offer.id, 'program_id': offer.program_id, 'name': offer.program.name, 'faculty': offer.program.faculty.code,
            'faculty_name': offer.program.faculty.name, 'color': offer.program.faculty.color,
            'partners': [f.code for f in offer.program.partner_faculties.all()],
            'degree': offer.degree, 'degree_label': offer.get_degree_display(), 'mode': offer.mode,
            'mode_label': offer.get_mode_display(), 'description': offer.program.description,
            'story': story, 'image': effective_img, 'image_url': editorial.image_url(effective_img, default_img),
            'capacity': offer.capacity, 'minimum': offer.minimum, 'confirmed': confirmed,
            'launch_ready': offer.state == 'launched' or offer.state == 'open' and confirmed >= offer.minimum,
            'configurable': catalogue.planning_open(offer.campaign, offer.degree) and not (stats and stats.applications),
            'awaiting_confirmation': counts.get('qualified', 0),
            'pending_review': counts.get('submitted', 0) + counts.get('correction', 0),
            'interested': interested, 'fee': str(offer.fee), 'state': offer.state,
            'tuition_per_semester': str(offer.tuition_per_semester) if offer.tuition_per_semester is not None else None,
            'publication_phase': phase, 'publication_message': publication_message,
            'state_label': offer.get_state_display(), 'threatened': threatened,
            'portfolio_required': offer.portfolio_required, 'portfolio_bonus': offer.portfolio_bonus,
            'photo_required': offer.photo_required, 'campaign_id': offer.campaign_id,
            'campaign_closed': offer.campaign.closed, 'block_reason': services.submission_block_reason(offer),
            'round': current.number if current else None,
            'application_end': current.application_end.isoformat() if current else None,
            'round_end': current.end.isoformat() if current else None,
            'open': bool(current and offer.campaign.now() < current.application_end and offer.state == 'open' and not offer.campaign.closed),
            'subjects': [s.subject for s in offer.allowed_subjects.all()],
            'professions': [p.name for p in offer.allowed_professions.all()],
            'source': offer.program.source, 'illustrative': offer.program.illustrative}


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def lecturers(request):
    """Publiczny punkt zwracający katalog sylwetek wykładowców (z uwzględnieniem zmian CMS)."""
    from .academic_staff import catalog
    return Response(catalog())


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def editorial_content(request):
    """Publiczny punkt udostępniający wszystkie aktualne sekcje redakcyjne przewodnika i linki PK."""
    return Response(editorial.all_editorial())


@api_view(['POST'])
def upload_editorial_media(request):
    """Pozwala administratorowi przesłać nową grafikę do CMS i zwraca jej bezpieczną referencję oraz URL."""
    services.require_staff(request.user, admin=True)
    kind = str(request.data.get('kind', 'photo')).strip()
    ref = editorial.save_uploaded_media(request.FILES.get('file'), kind=kind)
    services.audit(request.user, 'editorial.media_uploaded', ref, kind=kind)
    return Response({'image': ref, 'url': editorial.image_url(ref)}, status=201)


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def serve_editorial_media(request, filename):
    """Udostępnia zapisaną w CMS grafikę z nagłówkiem `nosniff` i kontrolą bezpieczeństwa nazwy pliku."""
    target = editorial.media_path(filename)
    if target is None or not target.is_file():
        raise Http404
    response = FileResponse(target.open('rb'))
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'public, max-age=3600'
    return response


def photo_data(photo):
    """Zwraca skrócone metadane zdjęcia profilowego (ID, wersję, status akceptacji i ścieżkę pobrania)."""
    if not photo:
        return None
    return {'id': photo.id, 'name': photo.original_name, 'version': photo.version, 'approved': bool(photo.approved_at),
            'url': f'/profile/photo/{photo.id}'}


def current_round_rankings():
    """Wybiera ostatni wynik bieżącej tury zgłoszenia. Wcześniejsze tury są dostępne w historii."""
    return (RankingEntry.objects.filter(publication__round_id=F('application__round_id'))
            .select_related('publication__round').order_by('application_id', '-publication__published_at', '-id')
            .distinct('application_id'))


def application_data(app, profile_photo, has_pesel, *, include_preview=True):
    """Buduje kompletny słownik danych zgłoszenia wraz z dokumentami, wynikiem rankingu i statusem ślubowania."""
    submitted = app.submitted_at is not None and app.status != 'draft'
    entry = next(iter(app.latest_rankings), None) if submitted else None
    photo = app.oath_photo if app.sworn_at else profile_photo
    oath_block = services.oath_problem(app, photo, has_pesel) if not app.sworn_at else ''
    card_from, card_until = services.student_card_period(app.offer.campaign) if app.sworn_at else (None, None)
    snapshot = app.input_snapshot if submitted else {}
    result = None
    if include_preview and snapshot:
        try:
            result = services.calculate(app).explanation
        except RuleError:
            pass
    help_text = STATUS_HELP.get(app.status, '')
    if app.status == 'confirmed':
        stats = getattr(app.offer, 'stats', None)
        count = stats.confirmed if stats else 0
        if app.offer.state == 'launched':
            help_text = 'Kierunek został uruchomiony. Masz potwierdzone miejsce.'
        elif count >= app.offer.minimum:
            help_text = 'Potwierdzono wymagane minimum miejsc. Kierunek ma wystartować.'
        else:
            help_text = f'Masz potwierdzone miejsce. Do uruchomienia kierunku potrzeba jeszcze {app.offer.minimum - count} potwierdzeń.'
    return {'id': app.id, 'public_id': str(app.public_id), 'offer_id': app.offer_id,
            'name': app.offer.program.name, 'degree': app.offer.degree, 'mode': app.offer.get_mode_display(),
            'color': app.offer.program.faculty.color, 'faculty': app.offer.program.faculty.code,
            'round': app.round.number, 'status': app.status, 'status_label': app.get_status_display(),
            'feedback': app.feedback, 'revision': app.revision, 'portfolio_url': app.portfolio_url,
            'bonus_claimed': app.bonus_claimed, 'payment_approved': app.payment_approved,
            'bonus_points': app.bonus_points, 'bonus_category': app.bonus_category,
            'photo': photo_data(photo), 'photo_approved': bool(photo and photo.approved_at), 'photo_required': app.offer.photo_required,
            'mode_code': app.offer.mode, 'is_demo': app.candidate.is_demo,
            'status_help': help_text,
            'needs_next_steps': app.status in services.REAPPLICATION_STATUSES or app.status == 'canceled',
            'campaign_closed': app.offer.campaign.closed, 'offer_state': app.offer.state,
            'sworn_at': app.sworn_at, 'student_number': app.student_number,
            'card_valid_from': card_from, 'card_valid_until': card_until,
            'can_oath': not app.sworn_at and not oath_block, 'oath_block': oath_block,
            'fee': str(app.offer.fee), 'portfolio_grade': app.portfolio_grade,
            'submitted_at': app.submitted_at if submitted else None, 'input': snapshot,
            'candidate': f"{snapshot.get('first_name', app.candidate.first_name)} {snapshot.get('last_name', app.candidate.last_name)}",
            'email': app.candidate.email, 'preview': result,
            'documents': [{'id': d.id, 'kind': d.kind, 'label': d.get_kind_display(), 'name': d.original_name, 'revision': d.revision,
                           'from_profile': bool(d.profile_source_id), 'profile_source_id': d.profile_source_id}
                          for d in app.documents.all() if d.kind != 'photo'],
            'result': {'rank': entry.rank, 'score': str(entry.score) if entry.score is not None else None,
                       'explanation': entry.explanation, 'version': entry.publication.version,
                       'round': entry.publication.round.number, 'decision': entry.decision} if entry else None}


def catalog_rows_for_campaign(campaign, *, offer_ids=None, program_degree=None):
    """Jedno źródło prawdy dla zserializowanych wierszy katalogu ofert (współdzielone przez API i portal webowy)."""
    if not campaign:
        return []
    offers_qs = (
        Offer.objects.filter(campaign=campaign)
        .select_related('program__faculty', 'campaign', 'stats')
        .prefetch_related('program__partner_faculties', 'allowed_subjects', 'allowed_professions', 'campaign__rounds')
        .order_by('program__faculty_id', 'program__name', 'degree', 'mode')
    )
    if offer_ids is not None:
        offers_qs = offers_qs.filter(pk__in=offer_ids)
    if program_degree is not None:
        prog_id, deg = program_degree
        offers_qs = offers_qs.filter(program_id=prog_id, degree=deg)
    offers = list(offers_qs)
    if not offers:
        return []
    ids = [o.id for o in offers]
    counts = defaultdict(dict)
    for row in (Application.objects.filter(offer_id__in=ids)
                .values('offer_id', 'round_id', 'status').annotate(total=Count('id'))):
        counts[(row['offer_id'], row['round_id'])][row['status']] = row['total']
    published = set(Publication.objects.filter(offer_id__in=ids).values_list('offer_id', 'round_id'))
    stories = editorial.get_programme_stories()
    return [offer_data(offer, counts, published, stories) for offer in offers]


def thresholds_rows_for_campaign(campaign, *, degree='', mode=''):
    """Jedno źródło prawdy dla tabeli progów punktowych (współdzielone przez API i portal webowy)."""
    if not campaign:
        return []
    rounds = list(campaign.rounds.all())
    qs = Offer.objects.filter(campaign=campaign).select_related('program__faculty')
    if degree:
        qs = qs.filter(degree=degree)
    if mode:
        qs = qs.filter(mode=mode)
    offers = list(qs.order_by('degree', 'mode', 'program__name'))
    latest = (Publication.objects.filter(offer_id__in=[o.id for o in offers])
              .order_by('offer_id', 'round_id', '-version').distinct('offer_id', 'round_id'))
    by_offer_round = {(pub.offer_id, pub.round_id): pub for pub in latest}
    rows = []
    for offer in offers:
        values = []
        for round_ in rounds:
            if round_.degree != offer.degree:
                continue
            pub = by_offer_round.get((offer.id, round_.id))
            if offer.state == 'canceled':
                label = 'nie uruchomiono'
            elif not pub:
                label = '-'
            elif offer.degree == 'PG':
                label = f'kolejność zgłoszeń • {pub.qualified_count} zakwal.'
            elif pub.cutoff is None:
                label = 'brak zakwalifikowanych'
            else:
                label = f'{pub.cutoff:.2f}' + (' pkt' if offer.degree == 'I' else ' (średnia)')
            values.append({'round': round_.number, 'label': label, 'version': pub.version if pub else None,
                           'historical_cutoff': str(pub.cutoff) if pub and pub.cutoff is not None else None})
        rows.append({'offer_id': offer.id, 'name': offer.program.name, 'faculty': offer.program.faculty.code,
                     'color': offer.program.faculty.color, 'degree': offer.degree, 'mode': offer.mode,
                     'mode_label': offer.get_mode_display(), 'state': offer.state, 'values': values})
    return rows


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def catalog(request):
    """Publiczny katalog kierunków i ofert dla wskazanej (lub bieżącej) edycji rekrutacji."""
    return Response(catalog_rows_for_campaign(requested_campaign(request)))


@api_view(['GET'])
@permission_classes([AllowAny])
def related_catalog_offers(request, offer_id):
    """Zwraca do trzech pokrewnych kierunków dla wybranej oferty (z pominięciem już wybranych przez kandydata)."""
    source = Offer.objects.select_related('campaign', 'program').get(pk=offer_id)
    return Response(catalogue.related_offers(source, request.user))


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def thresholds(request):
    """Publiczna tabela historycznych progów punktowych z opublikowanych tur wybranej edycji."""
    return Response(thresholds_rows_for_campaign(requested_campaign(request)))


def workspace_revision():
    """Wyznacza rosnący licznik zmian stanu rekrutacji (do wykrywania potrzeby odświeżenia widoku klienta)."""
    # Dziennik audytu jest wyłącznie dopisywany (append-only); zliczanie wykrywa też zatwierdzenia poza kolejnością.
    return AuditEvent.objects.exclude(action__in=[
        'document.downloaded', 'backup.created', 'enrollment.exported',
        'notification.read', 'notifications.read', 'support.message_sent', 'account.password_changed',
    ]).count()


def campaign_phases(rounds, now):
    """Zwraca listę aktywnych w danej chwili tur z informacją, czy przyjmowanie zgłoszeń jest otwarte."""
    return [{'degree': r['degree'], 'number': r['number'], 'accepting': now < r['application_end']}
            for r in rounds if r['start'] <= now < r['end']]


@api_view(['GET'])
def workspace(request):
    """Zwraca kompletny stan roboczy dla zalogowanego użytkownika zgodnie z jego rolą i wybraną edycją."""
    revision = workspace_revision()
    user = request.user
    unread_count = user.notifications.filter(read=False).count()
    session = {'revision': revision, 'user': user_data(user), 'unread_notifications': unread_count}
    if request.query_params.get('view') == 'session':
        return Response(session)
    campaign = requested_campaign(request)
    now = campaign.now()
    rounds = list(campaign.rounds.values('id', 'degree', 'number', 'start', 'application_end', 'end'))
    latest_rankings = current_round_rankings()
    apps = (Application.objects.filter(offer__campaign=campaign)
            .select_related('candidate', 'offer__program__faculty', 'offer__campaign', 'offer__stats', 'round', 'oath_photo')
            .prefetch_related(Prefetch('documents', Document.objects.order_by('kind', '-revision')),
                              Prefetch('ranking_entries', latest_rankings, to_attr='latest_rankings')))
    if user.role == 'candidate':
        apps = apps.filter(candidate=user)
    elif user.role == 'commission':
        apps = apps.exclude(status='draft')
    apps = list(apps.order_by('-created_at', '-id'))
    is_candidate = user.role == 'candidate'
    photo_users = {app.candidate_id for app in apps} | ({user.id} if is_candidate else set())
    photos = {p.user_id: p for p in (ProfilePhoto.objects.filter(user_id__in=photo_users)
                                   .order_by('user_id', '-version').distinct('user_id'))} if photo_users else {}
    identity_users = set(CandidateIdentity.objects.filter(user_id__in=photo_users).values_list('user_id', flat=True)) if photo_users else set()
    average = AcademicAverage.objects.filter(user=user).first() if is_candidate else None
    diploma = Diploma.objects.filter(user=user).first() if is_candidate else None
    contact = CandidateContact.objects.filter(user=user).first() if is_candidate else None
    residence = Residence.objects.filter(user=user).first() if is_candidate else None
    profile_payload = {
        'phone': contact.phone if contact else '',
        'average': str(average.value) if average else '',
        'has_pesel': user.id in identity_users,
        'photo': photo_data(photos.get(user.id)) if is_candidate else None,
        'complete': bool(is_candidate and user.id in identity_users and residence and contact and contact.phone),
        'address': {key: getattr(residence, key) if residence else '' for key in profiles.ADDRESS_FIELDS},
        'located': bool(residence and residence.latitude is not None),
        'portfolio_url': contact.portfolio_url if contact else '',
        'notification_email': contact.notification_email if contact else '',
        'mail_enabled': settings.PK_MAIL_ENABLED,
        'documents': [profile_document_data(doc) for doc in profiles.latest_documents(user)] if is_candidate else [],
        'document_kinds': list(ProfileDocument.Kind.choices),
        'diploma': diploma.title if diploma else '',
        'exams': list(user.exam_results.values('subject', 'level', 'value')) if is_candidate else [],
    }
    data = {**session, 'campaign': {
        'id': campaign.id, 'name': campaign.name, 'now': now, 'start': campaign.start,
        'end': campaign.end, 'demo': campaign.demo_clock is not None, 'closed': campaign.closed, 'scenario': campaign.demo_scenario,
        'rounds': rounds, 'phases': campaign_phases(rounds, now)},
        'applications': [application_data(app, photos.get(app.candidate_id), app.candidate_id in identity_users) for app in apps],
        'profile': profile_payload,
        'housing': housing.housing_workspace(user, campaign, residence),
        'notifications': list(user.notifications.order_by('-created_at').values()[:100]),
        'professions': sorted(set(AllowedProfession.objects.values_list('name', flat=True))),
        'subjects': sorted(set(AllowedSubject.objects.values_list('subject', flat=True))),
        'bonus_catalog': BONUS_CATALOG, 'oath_text': OATH_TEXT,
        'campaigns': list(Campaign.objects.order_by('-start', '-id').values('id', 'name', 'closed'))}
    if user.role in ['commission', 'admin']:
        data['faculties'] = list(Faculty.objects.order_by('name').values('id','code','name','color'))
        data['can_create_offer'] = any(not campaign.closed and r['number']==1 and now < r['start'] for r in rounds)
        submitted = [app for app in apps if app.submitted_at is not None]
        totals = Counter(app.status for app in submitted)
        data['insights'] = {
            'candidates': len({app.candidate_id for app in submitted}),
            'applications': len(submitted),
            'pending': totals['submitted'] + totals['correction'],
            'qualified': totals['qualified'],
            'confirmed': totals['confirmed'],
            'by_offer': dict(Counter(app.offer_id for app in submitted)),
            'by_round': [{'degree': degree, 'round': round_number, 'applications': count}
                         for (degree, round_number), count in sorted(Counter(
                             (app.offer.degree, app.round.number) for app in submitted).items())],
        }
    if user.role == 'admin':
        data['users'] = [user_data(u) for u in accounts.directory_accounts()[:100]]
        data['audit'] = list(AuditEvent.objects.order_by('-created_at').values('created_at', 'action', 'entity', 'details', 'actor__email')[:250])
        stories = editorial.get_programme_stories()
        paid_by_prog = defaultdict(list)
        for off in Offer.objects.filter(campaign=campaign).order_by('degree', 'mode', 'id'):
            if off.mode == 'N' or off.degree == 'PG':
                paid_by_prog[off.program_id].append({
                    'id': off.id, 'degree': off.degree, 'degree_label': off.get_degree_display(),
                    'mode': off.mode, 'mode_label': off.get_mode_display(),
                    'tuition_per_semester': str(off.tuition_per_semester) if off.tuition_per_semester is not None else '',
                    'state': off.state,
                })
        data['programs'] = [{
            'id': p.id, 'name': p.name, 'faculty': p.faculty.code, 'faculty_name': p.faculty.name,
            'description': p.description, 'source': p.source,
            'story': stories.get(p.name) or {'lead': '', 'project': '', 'career': '', 'image': ''},
            'default_image': content.FACULTY_IMAGES.get(p.faculty.code, 'kampus-pk.jpg'),
            'image': (stories.get(p.name) or {}).get('image') or content.FACULTY_IMAGES.get(p.faculty.code, 'kampus-pk.jpg'),
            'paid_offers': paid_by_prog.get(p.id, []),
        } for p in Program.objects.select_related('faculty').order_by('faculty__code', 'name')]
        first_round_start = min((r['start'] for r in rounds), default=None)
        data['campaign']['can_edit_schedule'] = bool(
            not campaign.closed
            and first_round_start is not None
            and now < first_round_start
            and not Publication.objects.filter(offer__campaign=campaign).exists()
            and not Application.objects.filter(offer__campaign=campaign).exclude(status='draft').exists()
        )
    return Response(data)


@api_view(['GET'])
def users_list(request):
    """Zwraca administratorowi wyszukiwalną listę kont użytkowników wraz z liczbą ich aktywnych sesji."""
    services.require_staff(request.user, admin=True)
    query = str(request.query_params.get('q', '')).strip()
    if query:
        qs = User.objects.filter(Q(email__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query))
    else:
        qs = accounts.directory_accounts()
    now = timezone.now()
    qs = qs.annotate(active_sessions=Count('session', filter=Q(session__expires_at__gt=now))).order_by('-is_active', 'role', 'email')[:100]
    rows = []
    for item in qs:
        row = user_data(item)
        row['active_sessions'] = item.active_sessions
        rows.append(row)
    return Response(rows)


@api_view(['GET'])
def user_applications(request, user_id):
    """Zwraca administratorowi listę zgłoszeń wskazanego kandydata w wybranej edycji rekrutacji."""
    services.require_staff(request.user, admin=True)
    campaign = requested_campaign(request)
    apps = (Application.objects.filter(candidate_id=user_id, offer__campaign=campaign)
            .select_related('offer__program').order_by('offer__program__name', 'offer__degree', 'offer__mode'))
    return Response([
        {'id': app.pk, 'name': app.offer.program.name, 'degree': app.offer.degree,
         'mode': app.offer.get_mode_display(), 'status': app.get_status_display()}
        for app in apps
    ])


@api_view(['GET'])
def state(request):
    """Lekki punkt odpytywania (polling) zwracający aktualną rewizję, zegar kampanii i aktywne tury."""
    revision = workspace_revision()
    campaign = requested_campaign(request)
    now = campaign.now()
    rounds = campaign.rounds.values('degree', 'number', 'start', 'application_end', 'end')
    return Response({'revision': revision,
                     'campaign_id': campaign.id, 'closed': campaign.closed, 'now': now,
                     'server_time': timezone.now(), 'phases': campaign_phases(rounds, now),
                     'latest_campaign_id': services.current_campaign().id})


@api_view(['POST'])
@transaction.atomic
def action(request):
    """Centralny transakcyjny punkt wykonywania poleceń (profil, zgłoszenia, weryfikacja, administracja, TOTP)."""
    user, data = request.user, request.data
    if not isinstance(data, dict):
        raise ValidationError('Żądanie musi zawierać obiekt JSON.')
    name = data.get('action')
    # Zanim przejdziemy do konkretnej akcji, rygorystycznie sprawdzamy typy wszystkich identyfikatorów i numerów wersji.
    identifiers = {
        'create_application': ['offer_id'], 'configure_offer': ['offer_id'], 'publish': ['offer_id'],
        'create_offer': ['campaign_id','faculty_id'], 'housing_apply': ['campaign_id'], 'housing_withdraw': ['campaign_id'],
        'save_draft': ['id'], 'submit': ['id'], 'review': ['id'], 'confirm': ['id'],
        'withdraw': ['id'], 'continue': ['id'], 'clock': ['campaign_id'], 'finalize': ['campaign_id'], 'role': ['user_id'],
        'admin_reset_recovery': ['user_id'], 'admin_disable_totp': ['user_id'], 'admin_revoke_sessions': ['user_id'],
        'admin_block_account': ['user_id'], 'admin_unblock_account': ['user_id'],
        'admin_remove_application': ['user_id', 'id'], 'read_notification': ['id'],
        'admin_update_program': ['program_id'], 'admin_update_campaign_schedule': ['campaign_id'],
        'photo_review': ['id'], 'oath': ['id'], 'restart': ['campaign_id'], 'demo_scenario': ['campaign_id']}
    for field_name in identifiers.get(name, []):
        value = data.get(field_name)
        if type(value) is not int or not 0 < value < 2**63:
            raise ValidationError('Brak poprawnego identyfikatora: ' + field_name)
    for field_name in ['expected_round', 'expected_revision']:
        if field_name in data and (type(data[field_name]) is not int or not 0 < data[field_name] < 2**63):
            raise ValidationError('Niepoprawna wersja danych. Odśwież widok.')
    photo_id = data.get('expected_photo_id')
    if photo_id is not None and (type(photo_id) is not int or not 0 < photo_id < 2**63):
        raise ValidationError('Niepoprawna wersja zdjęcia. Odśwież widok.')
    if name in ['photo_review', 'review'] and data.get('photo_approved') is True and photo_id is None:
        raise ValidationError('Wskaż obejrzaną wersję zdjęcia. Odśwież widok zgłoszenia.')
    if name == 'batch' and data.get('operation') == 'verify' and data.get('photo_approved') is True and 'expected_photos' not in data:
        raise ValidationError('Wskaż obejrzane wersje zdjęć. Odśwież listę zgłoszeń.')
    if 'expected_photos' in data:
        photos = data['expected_photos']
        if not isinstance(photos, dict) or len(photos) > 250 or any(v is not None and (type(v) is not int or not 0 < v < 2**63) for v in photos.values()):
            raise ValidationError('Niepoprawne wersje zdjęć. Odśwież widok.')
    for field_name in ['expected_rounds', 'expected_revisions']:
        if field_name in data:
            versions = data[field_name]
            if not isinstance(versions, dict) or len(versions) > 250 or any(type(v) is not int or not 0 < v < 2**63 for v in versions.values()):
                raise ValidationError('Niepoprawne wersje danych. Odśwież widok.')
    for field_name in ['bonus_claimed', 'bonus_approved', 'portfolio_required', 'portfolio_bonus', 'payment_matches', 'photo_approved', 'accepted', 'preview']:
        if field_name in data and type(data[field_name]) is not bool:
            raise ValidationError('Niepoprawna wartość logiczna: ' + field_name)
    if data.get('correction') is not None:
        correction = data['correction']
        if not isinstance(correction, dict) or type(correction.get('application_id')) is not int:
            raise ValidationError('Korekta musi wskazywać zgłoszenie.')
    if name == 'logout':
        if request.auth is not None:
            request.auth.delete()
    elif name in ('profile', 'profile_locate'):
        if user.role != 'candidate':
            raise PermissionDenied('Dane rekrutacyjne są dostępne na koncie kandydata.')
        coordinates = None
        if name == 'profile_locate':
            address = Residence(**profiles.address_values(data.get('address')))
            try:
                coordinates = profiles.geocode(address)
            except profiles.PostalCodeMismatch as error:
                return Response({'postal_code_suggestion': error.postal_code})
        User.objects.select_for_update().get(pk=user.pk)
        profiles.save_person(user,data)
        first, last = str(data.get('first_name', '')).strip(), str(data.get('last_name', '')).strip()
        if not first or not last or max(len(first), len(last)) > 100:
            raise ValidationError('Uzupełnij imię i nazwisko (do 100 znaków).')
        user.first_name, user.last_name = first, last
        user.save(update_fields=['first_name', 'last_name'])
        diploma = str(data.get('diploma', '')).strip()
        if len(diploma) > 120:
            raise ValidationError('Tytuł może mieć do 120 znaków.')
        if diploma:
            if not valid_higher_diploma_title(diploma):
                raise ValidationError('Podaj tytuł ukończenia studiów co najmniej I stopnia (np. inżynier, licencjat, magister).')
            Diploma.objects.update_or_create(user=user, defaults={'title': diploma})
        else:
            Diploma.objects.filter(user=user).delete()
        average = data.get('average')
        if average not in [None, '']:
            AcademicAverage.objects.update_or_create(user=user, defaults={'value': number(average, 2, 5)})
        else:
            AcademicAverage.objects.filter(user=user).delete()
        exams = data.get('exams', [])
        if not isinstance(exams, list) or len(exams) > 15:
            raise ValidationError('Dodaj maksymalnie 15 wyników.')
        allowed_subjects = set(AllowedSubject.objects.values_list('subject', flat=True)) | {'matematyka'}
        allowed_professions = set(AllowedProfession.objects.values_list('name', flat=True))
        user.exam_results.all().delete()
        seen_exams = set()
        for exam in exams:
            if not isinstance(exam, dict):
                raise ValidationError('Wynik egzaminu musi zawierać przedmiot, poziom i wartość.')
            level, subject = exam.get('level'), exam.get('subject')
            if level not in ['basic', 'extended', 'technical'] or subject not in (allowed_professions if level == 'technical' else allowed_subjects):
                raise ValidationError('Niepoprawny przedmiot lub kwalifikacja.')
            if level == 'basic' and subject != 'matematyka':
                raise ValidationError('Wskaźnik uwzględnia poziom podstawowy tylko z matematyki.')
            if (level, subject) in seen_exams:
                raise ValidationError(f'Wynik dla przedmiotu „{subject}” na tym poziomie został już wprowadzony.')
            seen_exams.add((level, subject))
            ExamResult.objects.create(user=user, level=level, subject=subject, value=number(exam.get('value')))
        services.audit(user, 'profile.updated', user.id)
        if coordinates is not None:
            latitude, longitude = coordinates
            Residence.objects.filter(user=user).update(latitude=latitude, longitude=longitude)
            services.audit(user, 'profile.residence_located', user.id)
            return Response({'distance': profiles.distance_km(latitude, longitude)})
    elif name == 'profile_demo_identity':
        campaign = services.current_campaign()
        if user.role != 'candidate' or not campaign or campaign.demo_clock is None:
            raise PermissionDenied('Dane demonstracyjne są dostępne na koncie kandydata w trybie demo.')
        User.objects.select_for_update().get(pk=user.pk)
        CandidateIdentity.objects.get_or_create(user=user, defaults={'pesel': demo_pesel(user.pk)})
        CandidateContact.objects.get_or_create(user=user,defaults={'phone':'000000000'})
        CandidateContact.objects.filter(user=user,phone='').update(phone='000000000')
        Residence.objects.get_or_create(user=user,defaults=profiles.demo_residence(0))
        services.audit(user, 'profile.demo_identity', user.id)
    elif name == 'create_application':
        return Response({'id': services.create_application(user, data['offer_id']).id})
    elif name == 'save_draft':
        services.save_draft(user, data['id'], data)
    elif name == 'submit':
        services.submit(user, data['id'], data.get('expected_round'))
    elif name == 'review':
        services.review(user, data['id'], data)
    elif name == 'photo_review':
        services.approve_photo(user, data['id'], data.get('photo_approved') is True, data.get('expected_revision'), data.get('expected_photo_id'))
    elif name == 'oath':
        app = services.take_oath(user, data['id'], data.get('accepted') is True)
        return Response({'student_number': app.student_number, 'sworn_at': app.sworn_at})
    elif name == 'batch':
        return Response(services.batch_operation(user, data.get('operation'), data.get('ids'), data, data.get('preview', False)))
    elif name == 'restart':
        return Response({'campaign_id': services.restart_campaign(user, data['campaign_id']).id})
    elif name == 'demo_scenario':
        from .demo import run_scenario
        return Response(run_scenario(user, data['campaign_id'], data.get('scenario')))
    elif name in ['confirm', 'withdraw', 'continue']:
        services.candidate_decision(user, data['id'], name)
    elif name == 'publish':
        pub = services.publish(user, data['offer_id'], str(data.get('reason', '')), data.get('correction'), data.get('expected_round'))
        return Response({'id': pub.id, 'qualified': pub.qualified_count, 'overflow': pub.overflow, 'version': pub.version,
                         'created': pub.was_created})
    elif name == 'clock':
        target = parse_datetime(str(data.get('target', '')))
        if not target or timezone.is_naive(target):
            raise ValidationError('Termin musi zawierać strefę czasową.')
        services.move_clock(user, data['campaign_id'], target)
    elif name == 'finalize':
        services.finalize(user, data['campaign_id'])
    elif name == 'read_notification':
        if not user.notifications.filter(pk=data['id']).update(read=True):
            raise Notification.DoesNotExist()
        services.audit(user, 'notification.read', data['id'])
    elif name == 'read_notifications':
        user.notifications.update(read=True)
        services.audit(user, 'notifications.read', user.id)
    elif name == 'configure_offer':
        catalogue.configure_offer(user,data)
    elif name == 'create_offer':
        return Response({'id':catalogue.create_offer(user,data).id},status=201)
    elif name in ['housing_apply','housing_withdraw']:
        item = housing.change_request(user,data['campaign_id'],data.get('preferred'),withdraw=name=='housing_withdraw')
        return Response({'id':item.id if item else None})
    elif name == 'role':
        services.require_staff(user, admin=True)
        target = User.objects.select_for_update().get(pk=data['user_id'])
        role = data.get('role')
        if target.id == user.id:
            raise ValidationError('Nie można zmienić własnej roli.')
        if target.role == User.Role.CANDIDATE or target.applications.exists():
            raise ValidationError(
                'Konta kandydata nie można zmienić w konto pracownika uczelni. '
                'Utwórz osobne konto pracownika w panelu administracji.'
            )
        if role not in (User.Role.COMMISSION, User.Role.ADMIN):
            raise ValidationError(
                'Dla pracownika uczelni można przełączać wyłącznie role Komisja rekrutacyjna oraz Administrator.'
            )
        old = target.role
        if old == role:
            raise ValidationError('To konto ma już wybraną rolę.')
        target.role = role
        target.save(update_fields=['role'])
        Session.objects.filter(user=target).delete()
        services.audit(user, 'account.role', target.id, before=old, after=role)
    elif name == 'create_staff':
        services.require_staff(user, admin=True)
        email = str(data.get('email', '')).strip().lower()
        validate_email(email)
        if len(email) > 150:
            raise ValidationError('Adres e-mail może mieć najwyżej 150 znaków.')
        first = str(data.get('first_name', '')).strip()
        last = str(data.get('last_name', '')).strip()
        if not first or not last or len(first) > 100 or len(last) > 100:
            raise ValidationError('Wpisz imię i nazwisko pracownika (każde do 100 znaków).')
        role = str(data.get('role', '')).strip()
        if role not in (User.Role.COMMISSION, User.Role.ADMIN):
            raise ValidationError('Wybierz rolę pracownika uczelni: Komisja rekrutacyjna lub Administrator.')
        if User.objects.filter(Q(email=email) | Q(username=email)).exists():
            raise ValidationError('Konto z tym adresem e-mail już istnieje.')
        password = str(data.get('password', ''))
        staff_user = User(username=email, email=email, first_name=first, last_name=last, role=role)
        validate_password(password, staff_user)
        recovery = secrets.token_hex(16)
        staff_user.recovery_hash = make_password(recovery)
        staff_user.set_password(password)
        staff_user.save()
        services.audit(user, 'account.staff_created', staff_user.id, email=staff_user.email, role=role)
        return Response({'user': user_data(staff_user), 'recovery_code': recovery}, status=201)
    elif name == 'admin_reset_recovery':
        services.require_staff(user, admin=True)
        target = User.objects.select_for_update().get(pk=data['user_id'])
        if target.id == user.id:
            raise ValidationError('Nie można zresetować własnego kodu odzyskiwania w tym panelu.')
        recovery = secrets.token_hex(16)
        target.recovery_hash = make_password(recovery)
        target.save(update_fields=['recovery_hash'])
        revoked, _ = Session.objects.filter(user=target).delete()
        services.audit(user, 'account.recovery_reset_by_admin', target.id, email=target.email, revoked=revoked)
        return Response({'recovery_code': recovery, 'email': target.email, 'revoked': revoked})
    elif name == 'admin_disable_totp':
        services.require_staff(user, admin=True)
        target = User.objects.select_for_update().get(pk=data['user_id'])
        if target.id == user.id:
            raise ValidationError('Własne uwierzytelnianie dwuetapowe wyłącz w „Ustawieniach bezpieczeństwa”.')
        if not target.totp_secret and not target.totp_pending:
            raise ValidationError('To konto nie ma włączonej weryfikacji dwuetapowej.')
        target.totp_secret = target.totp_pending = ''
        target.totp_last_step = 0
        target.save(update_fields=['totp_secret', 'totp_pending', 'totp_last_step'])
        revoked, _ = Session.objects.filter(user=target).delete()
        services.audit(user, 'account.totp_disabled_by_admin', target.id, email=target.email, revoked=revoked)
        return Response({'email': target.email, 'revoked': revoked})
    elif name == 'admin_revoke_sessions':
        services.require_staff(user, admin=True)
        target = User.objects.select_for_update().get(pk=data['user_id'])
        if target.id == user.id:
            raise ValidationError('Aby wylogować własne konto, użyj przycisku „Wyloguj”.')
        revoked, _ = Session.objects.filter(user=target).delete()
        services.audit(user, 'account.sessions_revoked', target.id, email=target.email, revoked=revoked)
        return Response({'email': target.email, 'revoked': revoked})
    elif name == 'change_password':
        accounts.change_password(user, request.auth.pk, data.get('current_password'), data.get('new_password'),
                                 data.get('confirmation'))
        return Response({'ok': True})
    elif name == 'set_theme':
        return Response({'theme': accounts.set_theme(user, data.get('theme'))})
    elif name in ('admin_block_account', 'admin_unblock_account', 'admin_remove_application'):
        services.require_staff(user, admin=True)
        reason = str(data.get('reason') or '').strip()
        if not reason or len(reason) > 500:
            raise ValidationError('Podaj powód operacji (do 500 znaków).')
        result = ''
        if name == 'admin_remove_application' or (name == 'admin_block_account' and 'id' in data):
            app_id = data['id']
            if type(app_id) is not int or not 0 < app_id < 2**63:
                raise ValidationError('Wskaż poprawne zgłoszenie.')
            result = accounts.remove_application(user, data['user_id'], data['id'], reason)
        if name == 'admin_remove_application':
            return Response({'result': result})
        account = accounts.set_blocked(user, data['user_id'], name == 'admin_block_account', reason)
        return Response({'user': user_data(account), 'result': result})
    elif name == 'admin_update_program':
        services.require_staff(user, admin=True)
        program = Program.objects.select_for_update().select_related('faculty').get(pk=data['program_id'])
        description = str(data.get('description', '')).strip()
        if not description or len(description) > 3000:
            raise ValidationError('Opis kierunku jest wymagany (do 3000 znaków).')
        source = profiles.secure_link(data.get('source', program.source))
        program.description = description
        program.source = source
        program.save(update_fields=['description', 'source'])
        story = data.get('story')
        has_image = 'image' in data or (isinstance(story, dict) and 'image' in story)
        img_val = data.get('image') if 'image' in data else (story.get('image') if isinstance(story, dict) else None)
        if isinstance(story, dict):
            editorial.save_programme_story(
                program.name,
                story.get('lead', ''),
                story.get('project', ''),
                story.get('career', ''),
                image=img_val if has_image else None,
            )
        elif has_image:
            existing_story = editorial.get_programme_stories().get(program.name) or {}
            editorial.save_programme_story(
                program.name,
                existing_story.get('lead', ''),
                existing_story.get('project', ''),
                existing_story.get('career', ''),
                image=img_val,
            )
        tuitions_in = data.get('offer_tuitions')
        updated_tuitions = {}
        if isinstance(tuitions_in, dict) and tuitions_in:
            for raw_oid, raw_price in tuitions_in.items():
                if not str(raw_oid).isdigit():
                    raise ValidationError('Niepoprawny identyfikator oferty przy edycji czesnego.')
                off = Offer.objects.select_for_update().select_related('campaign').get(
                    pk=int(raw_oid), program=program,
                )
                if off.campaign.closed:
                    raise ValidationError('Nie można zmieniać czesnego w zamkniętej edycji rekrutacji.')
                if not (off.mode == 'N' or off.degree == 'PG'):
                    raise ValidationError('Czesne można ustawiać wyłącznie dla studiów płatnych (niestacjonarnych i podyplomowych).')
                price = number(str(raw_price).strip().replace(',', '.'), 1, 100000)
                if off.tuition_per_semester != price:
                    off.tuition_per_semester = price
                    off.save(update_fields=['tuition_per_semester'])
                    updated_tuitions[str(off.id)] = str(price)
        services.audit(user, 'program.updated', program.id, name=program.name, tuitions=updated_tuitions)
        return Response({'ok': True, 'program_id': program.id, 'tuitions': updated_tuitions})
    elif name == 'admin_update_dormitory':
        services.require_staff(user, admin=True)
        code = str(data.get('code', '')).strip().upper()
        dorm = Dormitory.objects.select_for_update().get(pk=code)
        dorm_name = ' '.join(str(data.get('name', '')).split())
        address = ' '.join(str(data.get('address', '')).split())
        desc = ' '.join(str(data.get('description', '')).split())
        if not dorm_name or len(dorm_name) > 50:
            raise ValidationError('Podaj nazwę akademika (maks. 50 znaków).')
        if not address or len(address) > 150:
            raise ValidationError('Podaj adres akademika (maks. 150 znaków).')
        if not desc or len(desc) > 1000:
            raise ValidationError('Podaj opis akademika (maks. 1000 znaków).')
        try:
            seats = int(data.get('seats'))
        except (TypeError, ValueError):
            raise ValidationError('Liczba miejsc w akademiku musi być dodatnią liczbą całkowitą.') from None
        if not 1 <= seats <= 5000:
            raise ValidationError('Liczba miejsc w akademiku musi mieścić się w przedziale 1–5000.')
        if seats != dorm.seats:
            latest_camp = services.current_campaign()
            if latest_camp and latest_camp.closed:
                raise ValidationError('Liczbę miejsc w akademiku można zmieniać przed zakończeniem naboru i przydziałem miejsc.')
        dorm.name, dorm.address, dorm.description, dorm.seats = dorm_name, address, desc, seats
        dorm.save(update_fields=['name', 'address', 'description', 'seats'])
        services.audit(user, 'dormitory.updated', dorm.code, name=dorm.name, seats=dorm.seats)
        return Response({'ok': True, 'dorm': housing.dorm_data(dorm)})
    elif name == 'admin_update_campaign_schedule':
        services.require_staff(user, admin=True)
        campaign = Campaign.objects.select_for_update().get(pk=data['campaign_id'])
        if campaign.closed:
            raise ValidationError('Nie można edytować zamkniętej edycji rekrutacji.')
        camp_name = ' '.join(str(data.get('name', '')).split())
        if len(camp_name) < 3 or len(camp_name) > 100:
            raise ValidationError('Nazwa edycji musi mieć od 3 do 100 znaków.')
        rounds_in = data.get('rounds')
        rounds_updated = False
        if rounds_in is not None:
            if not isinstance(rounds_in, list) or not rounds_in:
                raise ValidationError('Lista tur harmonogramu jest niepoprawna.')
            existing_rounds = {r.id: r for r in campaign.rounds.select_for_update().all()}
            first_start = min((r.start for r in existing_rounds.values()), default=None)
            if (first_start is None or campaign.now() >= first_start
                    or Publication.objects.filter(offer__campaign=campaign).exists()
                    or Application.objects.filter(offer__campaign=campaign).exclude(status='draft').exists()):
                raise ValidationError('Daty tur można zmieniać wyłącznie przed rozpoczęciem pierwszej tury (w fazie planowania).')
            if len(rounds_in) != len(existing_rounds):
                raise ValidationError('Podaj kompletny zestaw wszystkich tur bieżącej edycji.')
            parsed_by_degree = defaultdict(list)
            seen = set()
            for item in rounds_in:
                if not isinstance(item, dict) or type(item.get('id')) is not int or item['id'] not in existing_rounds:
                    raise ValidationError('Niepoprawny identyfikator tury w harmonogramie.')
                rid = item['id']
                if rid in seen:
                    raise ValidationError('Zduplikowana tura w harmonogramie.')
                seen.add(rid)
                st = parse_datetime(str(item.get('start', '')))
                ae = parse_datetime(str(item.get('application_end', '')))
                en = parse_datetime(str(item.get('end', '')))
                if not (st and ae and en) or any(timezone.is_naive(dt) for dt in (st, ae, en)):
                    raise ValidationError('Wszystkie daty tur muszą być poprawne i zawierać strefę czasową.')
                if not (st < ae < en):
                    raise ValidationError('Dla każdej tury musi zachodzić: start < koniec zapisów < koniec tury.')
                r_obj = existing_rounds[rid]
                parsed_by_degree[r_obj.degree].append((r_obj.number, r_obj, st, ae, en))
            final_ends = set()
            all_starts = []
            for degree, items in parsed_by_degree.items():
                items.sort(key=lambda x: x[0])
                for idx in range(len(items) - 1):
                    if items[idx][4] > items[idx + 1][2]:
                        raise ValidationError(f'Tury dla stopnia {degree} nie mogą na siebie nachodzić.')
                final_ends.add(items[-1][4])
                all_starts.append(items[0][2])
            if len(final_ends) != 1:
                raise ValidationError('Wszystkie stopnie (I, II, podyplomowe) muszą kończyć nabór we wspólnym terminie (F04).')
            for items in parsed_by_degree.values():
                for _, r_obj, st, ae, en in items:
                    r_obj.start, r_obj.application_end, r_obj.end = st, ae, en
                    r_obj.save(update_fields=['start', 'application_end', 'end'])
            campaign.start = min(all_starts)
            campaign.end = next(iter(final_ends))
            rounds_updated = True
        campaign.name = camp_name
        campaign.save(update_fields=['name', 'start', 'end'])
        services.audit(user, 'campaign.schedule_updated', campaign.id, name=campaign.name, rounds_updated=rounds_updated)
        return Response({'ok': True, 'campaign_id': campaign.id, 'rounds_updated': rounds_updated})
    elif name == 'admin_update_editorial':
        services.require_staff(user, admin=True)
        section = str(data.get('section', '')).strip()
        payload = data.get('payload')
        savers = {
            'discover': editorial.save_discover,
            'campus': editorial.save_campus,
            'krakow': editorial.save_krakow,
            'slides': editorial.save_slides,
            'links': editorial.save_links,
            'lecturers': editorial.save_lecturers,
        }
        if section not in savers:
            raise ValidationError('Nieznana sekcja treści do zapisu.')
        updated = savers[section](payload)
        services.audit(user, 'editorial.updated', section)
        return Response({'ok': True, 'section': section, 'data': updated})
    elif name == 'admin_reset_editorial':
        services.require_staff(user, admin=True)
        section = str(data.get('section', 'all')).strip()
        updated = editorial.reset_section(section)
        services.audit(user, 'editorial.reset', section)
        return Response({'ok': True, 'section': section, 'editorial': updated})
    elif name == 'totp_setup':
        user = User.objects.select_for_update().get(pk=user.pk)
        if user.totp_secret:
            raise ValidationError('Weryfikacja dwuetapowa jest już włączona.')
        user.totp_pending = pyotp.random_base32()
        user.save(update_fields=['totp_pending'])
        return Response({'secret': user.totp_pending, 'uri': pyotp.TOTP(user.totp_pending).provisioning_uri(user.email, issuer_name='Rekrutacja PK – projekt')})
    elif name == 'totp_enable':
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.totp_pending or not pyotp.TOTP(user.totp_pending).verify(str(data.get('code', '')), valid_window=0):
            raise ValidationError('Niepoprawny kod. Najpierw dodaj klucz do aplikacji uwierzytelniającej.')
        recovery = secrets.token_hex(16)
        user.totp_secret, user.totp_pending = user.totp_pending, ''
        user.totp_last_step = int(time.time()) // 30
        user.recovery_hash = make_password(recovery)
        user.save()
        services.audit(user, 'account.totp_enabled', user.id)
        return Response({'recovery_code': recovery})
    elif name == 'totp_disable':
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.check_password(str(data.get('password', ''))):
            raise ValidationError('Podaj poprawne hasło do konta.')
        if not user.totp_secret:
            raise ValidationError('Weryfikacja dwuetapowa nie jest włączona.')
        check_totp(user, str(data.get('code', '')))
        user.totp_secret = user.totp_pending = ''
        user.totp_last_step = 0
        user.save(update_fields=['totp_secret', 'totp_pending', 'totp_last_step'])
        sessions = Session.objects.filter(user=user)
        if getattr(request.auth, 'pk', None) is not None:
            sessions = sessions.exclude(pk=request.auth.pk)
        sessions.delete()
        services.audit(user, 'account.totp_disabled', user.id)
    else:
        raise ValidationError('Nieznana operacja.')
    return Response({'ok': True})


def clean_filename(name):
    """Oczyszcza nazwę przesłanego lub pobieranego pliku ze ścieżek katalogów i znaków sterujących."""
    raw = Path(str(name or 'plik')).name
    cleaned = ''.join(ch for ch in raw if ord(ch) >= 32 and ord(ch) != 127).replace('/', '_').replace('\\', '_').strip()
    return (cleaned or 'plik')[:200]


def _private_attachment(stream, filename):
    response = FileResponse(stream, as_attachment=True, filename=clean_filename(filename))
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store, max-age=0'
    return response


def sanitize_upload(file, kind):
    """Sprawdza rozmiar (do 10 MB), sygnaturę PDF/PNG/JPG, usuwa metadane EXIF obrazów przez Pillow (N03) i zwraca `(plik, sha256)`."""
    if file is None:
        raise ValidationError('Wybierz plik do przesłania.')
    if file.size > 10 * 1024 * 1024:
        raise ValidationError('Maksymalny rozmiar pliku to 10 MB.')
    ext = Path(file.name).suffix.lower()
    content = file.read()
    if kind == 'photo' and ext not in ['.png', '.jpg', '.jpeg']:
        raise ValidationError('Zdjęcie powinno być plikiem PNG lub JPG.')
    clean_name = clean_filename(file.name)
    try:
        if ext == '.pdf':
            from pypdf import PdfReader
            if not content.startswith(b'%PDF-'):
                raise ValueError()
            pdf = PdfReader(io.BytesIO(content))
            if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 100:
                raise ValueError()
            out_bytes = content
            mime = 'application/pdf'
        elif ext in ['.png', '.jpg', '.jpeg']:
            from PIL import Image, ImageOps
            expected_fmt = 'PNG' if ext == '.png' else 'JPEG'
            with Image.open(io.BytesIO(content)) as probe:
                if probe.format != expected_fmt:
                    raise ValueError()
                if probe.width * probe.height > 25000000:
                    raise ValueError()
                if kind == 'photo' and (probe.width < 200 or probe.height < 200):
                    raise ValueError()
                probe.verify()
            # Ponowne kodowanie obrazu przez Pillow usuwa metadane EXIF/GPS i koryguje orientację zdjęcia z telefonu.
            with Image.open(io.BytesIO(content)) as img:
                img = ImageOps.exif_transpose(img)
                buf = io.BytesIO()
                if expected_fmt == 'PNG':
                    if img.mode not in ('RGB', 'RGBA', 'L', 'LA'):
                        img = img.convert('RGBA')
                    img.save(buf, format='PNG', optimize=True)
                    mime = 'image/png'
                else:
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    img.save(buf, format='JPEG', quality=90, optimize=True)
                    mime = 'image/jpeg'
                out_bytes = buf.getvalue()
            if len(out_bytes) > 10 * 1024 * 1024:
                raise ValueError()
        else:
            raise ValueError()
    except Exception:
        if kind == 'photo':
            raise ValidationError('Zdjęcie musi mieć format PNG lub JPG, co najmniej 200 × 200 px i najwyżej 25 mln pikseli.')
        raise ValidationError('Dozwolony jest poprawny PDF (1–100 stron, bez hasła), PNG lub JPG do 25 mln pikseli.')
    from django.core.files.uploadedfile import SimpleUploadedFile
    cleaned = SimpleUploadedFile(clean_name, out_bytes, content_type=mime)
    return cleaned, hashlib.sha256(out_bytes).hexdigest()


def validate_upload(file, kind):
    """Waliduje plik i zwraca jego skrót SHA-256 po oczyszczeniu metadanych EXIF."""
    _, digest = sanitize_upload(file, kind)
    return digest


@transaction.atomic
def save_profile_photo_upload(user, file):
    """Współdzielone transakcyjne przesyłanie zdjęcia profilowego kandydata (API i portal webowy)."""
    if user.role != 'candidate':
        raise PermissionDenied('Zdjęcie może dodać właściciel profilu kandydata.')
    cleaned_file, digest = sanitize_upload(file, 'photo')
    # Ta sama kolejność blokad co w weryfikacji i kopii zapasowej; blokada użytkownika chroni też między edycjami.
    campaign = services.current_campaign()
    if campaign:
        Campaign.objects.select_for_update().get(pk=campaign.id)
    User.objects.select_for_update().get(pk=user.id)
    previous = services.current_photo(user.id)
    if previous and previous.sha256 == digest:
        return previous
    photo = ProfilePhoto.objects.create(user=user, file=cleaned_file, original_name=cleaned_file.name,
                                        sha256=digest, version=previous.version + 1 if previous else 1)
    services.audit(user, 'profile.photo_uploaded', user.id, version=photo.version)
    return photo


@api_view(['POST'])
def upload_profile_photo(request):
    """Punkt API przyjmujący zdjęcie profilowe kandydata i zwracający metadane zapisanej wersji."""
    return Response(photo_data(save_profile_photo_upload(request.user, request.FILES.get('file'))))


@api_view(['GET'])
def download_profile_photo(request, photo_id):
    """Udostępnia zdjęcie profilowe właścicielowi albo komisji (wyłącznie po złożeniu zgłoszenia)."""
    photo = ProfilePhoto.objects.get(pk=photo_id)
    user = request.user
    if user.id != photo.user_id:
        services.require_staff(user)
        if not Application.objects.filter(candidate_id=photo.user_id).exclude(status='draft').exists():
            raise PermissionDenied('Zdjęcie jest dostępne przy złożonym zgłoszeniu.')
    services.audit(user, 'document.downloaded', photo.user_id, profile_photo=photo.id)
    return _private_attachment(photo.file.open('rb'), photo.original_name)


def profile_document_data(doc):
    """Zwraca słownik metadanych dokumentu profilowego (typ, nazwę pliku, wersję i adres pobrania)."""
    return {'id':doc.id,'kind':doc.kind,'label':doc.get_kind_display(),'name':doc.original_name,'version':doc.version,
            'url':f'/profile/document/{doc.id}'}


@transaction.atomic
def save_profile_document_upload(user, kind, file):
    """Współdzielone transakcyjne przesyłanie wielokrotnych dokumentów profilowych kandydata (API i portal webowy)."""
    if user.role != 'candidate':
        raise PermissionDenied('Dokumenty dodaje właściciel profilu.')
    if kind not in ProfileDocument.Kind.values:
        raise ValidationError('Wybierz typ dokumentu.')
    cleaned_file, digest = sanitize_upload(file, kind)
    campaign = services.current_campaign()
    if campaign:
        Campaign.objects.select_for_update().get(pk=campaign.id)
    User.objects.select_for_update().get(pk=user.id)
    previous = ProfileDocument.objects.filter(user=user, kind=kind).order_by('-version').first()
    if previous and previous.sha256 == digest:
        return previous
    doc = ProfileDocument.objects.create(user=user, kind=kind, version=previous.version + 1 if previous else 1,
                                         file=cleaned_file, original_name=cleaned_file.name, sha256=digest)
    services.audit(user, 'profile.document_uploaded', user.id, kind=kind, version=doc.version)
    return doc


@api_view(['POST'])
def upload_profile_document(request):
    """Punkt API przyjmujący wielokrotny dokument w profilu kandydata (świadectwo, dyplom, portfolio, osiągnięcie)."""
    doc = save_profile_document_upload(request.user, request.data.get('kind'), request.FILES.get('file'))
    return Response(dict(profile_document_data(doc), workspace_revision=workspace_revision()))


@api_view(['GET'])
def download_profile_document(request, document_id):
    """Pobiera dokument z profilu (wyłącznie dla zalogowanego właściciela profilu)."""
    doc = ProfileDocument.objects.get(pk=document_id)
    if doc.user_id != request.user.id:
        raise PermissionDenied('Dokument jest dostępny w profilu właściciela.')
    services.audit(request.user, 'document.downloaded', doc.user_id, profile_document=doc.id)
    return _private_attachment(doc.file.open('rb'), doc.original_name)


@api_view(['POST'])
def locate_residence(request):
    """Wyznacza współrzędne geograficzne zapisanego adresu kandydata przez Geoportal i zwraca dystans do kampusu."""
    user = request.user
    if user.role != 'candidate':
        raise PermissionDenied('Adres jest dostępny w profilu kandydata.')
    resident = Residence.objects.filter(user=user).first()
    if not resident:
        raise ValidationError('Zapisz adres w profilu.')
    saved = {key:getattr(resident,key) for key in profiles.ADDRESS_FIELDS if key != 'apartment'}
    latitude, longitude = profiles.geocode(resident)
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.id)
        # Zapisujemy współrzędne tylko wtedy, gdy adres w profilu nie zmienił się podczas zapytania do Geoportalu.
        if Residence.objects.filter(user=user,**saved).update(latitude=latitude,longitude=longitude) != 1:
            raise ValidationError('Adres zmienił się. Ponownie ustal położenie.')
        services.audit(user,'profile.residence_located',user.id)
    return Response({'distance':profiles.distance_km(latitude,longitude)})


@transaction.atomic
def save_application_document_upload(user, application_id, kind, file):
    """Współdzielone transakcyjne przesyłanie dokumentów przypisanych do zgłoszenia, np. opłaty (API i portal webowy)."""
    app = services.locked_application(application_id, user)
    if kind == 'photo':
        raise ValidationError('Zdjęcie dodaje się w zakładce „Mój profil”.')
    services.check_open(app.offer, services.active_round(app.offer))
    if app.status not in ['draft', 'correction']:
        raise ValidationError('Dokumenty można dodać do szkicu lub zgłoszenia do uzupełnienia.')
    if kind not in ['education', 'fee', 'portfolio', 'bonus']:
        raise ValidationError('Wybierz typ dokumentu.')
    cleaned_file, digest = sanitize_upload(file, kind)
    revision = (app.documents.filter(kind=kind).aggregate(m=Max('revision'))['m'] or 0) + 1
    doc = Document.objects.create(application=app, kind=kind, revision=revision, file=cleaned_file,
                                  original_name=cleaned_file.name, sha256=digest)
    services.audit(user, 'document.uploaded', app.public_id, kind=kind, revision=revision, hash=doc.sha256)
    app.revision += 1
    app.save(update_fields=['revision'])
    return doc


@api_view(['POST'])
def upload(request, application_id):
    """Punkt API przesyłania załącznika przypisanego do zgłoszenia (np. potwierdzenia opłaty rekrutacyjnej)."""
    doc = save_application_document_upload(request.user, application_id, request.data.get('kind'), request.FILES.get('file'))
    return Response({'id': doc.id})


@api_view(['GET'])
def download(request, document_id):
    """Pobiera załącznik zgłoszenia z kontrolą uprawnień (komisja nie widzi prywatnych szkiców kandydata)."""
    doc = Document.objects.select_related('application').get(pk=document_id)
    if request.user.role == 'candidate' and doc.application.candidate_id != request.user.id:
        raise PermissionDenied('Nie masz dostępu do tego dokumentu.')
    if request.user.role != 'candidate' and doc.application.status == 'draft':
        raise PermissionDenied('Dokumenty roboczego szkicu są dostępne dla komisji dopiero po złożeniu zgłoszenia.')
    services.audit(request.user, 'document.downloaded', doc.application.public_id, document=doc.id)
    return _private_attachment(doc.file.open('rb'), doc.original_name)


def csv_safe(value):
    """Neutralizuje komórki CSV zaczynające się od znaków formuł arkuszy kalkulacyjnych (CSV injection)."""
    value = str(value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')) else value


@api_view(['GET'])
def export(request):
    """Eksportuje listę kandydatów z potwierdzonym miejscem do pliku CSV (UTF-8 z BOM, rozdzielacz `;`)."""
    offer_id = request.query_params.get('offer_id')
    if offer_id is not None and (not offer_id.isascii() or not offer_id.isdigit() or len(offer_id) > 18):
        raise ValidationError('Wskaż poprawną ofertę.')
    return enrollment_csv(request.user, requested_campaign(request), int(offer_id) if offer_id else None)


def enrollment_csv(user, campaign, offer_id=None):
    """Generuje bezpieczny plik CSV (z BOM UTF-8 dla Excela) z listą kandydatów, którzy potwierdzili miejsce."""
    services.require_staff(user)
    qs = Application.objects.filter(status='confirmed', offer__campaign=campaign).select_related('candidate', 'offer__program')
    if offer_id is not None:
        if not Offer.objects.filter(pk=offer_id, campaign=campaign).exists():
            raise Offer.DoesNotExist()
        qs = qs.filter(offer_id=offer_id)
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';')
    writer.writerow(['ID zgłoszenia', 'Imię', 'Nazwisko', 'E-mail', 'Kierunek', 'Stopień', 'Tryb', 'Status kierunku'])
    rows = qs.order_by('candidate__last_name', 'candidate__first_name', 'id')
    for a in rows:
        writer.writerow([csv_safe(v) for v in [a.public_id, a.candidate.first_name, a.candidate.last_name,
                         a.candidate.email, a.offer.program.name, a.offer.degree, a.offer.get_mode_display(), a.offer.get_state_display()]])
    services.audit(user, 'enrollment.exported', offer_id or 'csv', campaign=campaign.pk, count=len(rows))
    response = HttpResponse(('\ufeff' + out.getvalue()).encode('utf-8'), content_type='text/csv; charset=utf-8')
    filename = f'przyjeci-oferta-{offer_id}.csv' if offer_id is not None else 'przyjeci.csv'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store, max-age=0'
    return response


@api_view(['GET'])
def publications(request, offer_id):
    """Zwraca komisji historię wszystkich opublikowanych wersji list rankingowych dla wybranej oferty."""
    services.require_staff(request.user)
    rows = []
    for pub in Publication.objects.filter(offer_id=offer_id).select_related('round').order_by('-round__number', '-version'):
        rows.append({'id': pub.id, 'round': pub.round.number, 'version': pub.version,
                     'published_at': pub.published_at, 'reason': pub.reason,
                     'entries': [{'rank': e.rank, 'candidate': f'{e.application.candidate.first_name} {e.application.candidate.last_name}',
                                  'score': str(e.score) if e.score is not None else None, 'decision': e.decision}
                                 for e in pub.entries.select_related('application__candidate').order_by('rank', 'id')]})
    return Response(rows)


@api_view(['GET'])
def history(request, application_id):
    """Zwraca pełną historię opublikowanych wyników rankingowych konkretnego zgłoszenia wraz z uzasadnieniem."""
    app = Application.objects.get(pk=application_id)
    if request.user.role == 'candidate' and app.candidate_id != request.user.id:
        raise PermissionDenied('To zgłoszenie nie należy do Ciebie.')
    if request.user.role != 'candidate' and app.status == 'draft':
        raise PermissionDenied('Nieprzesłany szkic zgłoszenia jest prywatny dla kandydata.')
    return Response([{'round': e.publication.round.number, 'version': e.publication.version,
                      'reason': e.publication.reason, 'rank': e.rank,
                      'published_at': e.publication.published_at, 'decision': e.decision,
                      'explanation': e.explanation,
                      'score': str(e.score) if e.score is not None else None}
                     for e in app.ranking_entries.select_related('publication__round').order_by('-publication__published_at')])


@api_view(['GET'])
def ranking(request, offer_id):
    """Udostępnia komisji roboczy podgląd rankingu wybranej oferty przed publikacją oficjalnej listy."""
    return Response(services.ranking_preview(request.user, offer_id))


@api_view(['POST'])
def backup(request):
    """Tworzy pełną kopię zapasową ZIP (baza, media, CMS) i zwraca ją administratorowi jako załącznik."""
    services.require_staff(request.user, admin=True)
    from backups import make_backup
    archive = make_backup()
    services.audit(request.user, 'backup.created', archive.name)
    return _private_attachment(archive.open('rb'), archive.name)
