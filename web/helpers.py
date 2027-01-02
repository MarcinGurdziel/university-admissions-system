"""Wspólne funkcje pomocnicze portalu webowego do pobierania, formatowania i prezentacji danych.

Łączy warstwę widoków przeglądarkowych z usługami z modułu ``admissions``: formatuje
daty i odległości po polsku, tłumaczy błędy techniczne na przyjazne komunikaty,
buduje listy ofert, zgłoszeń i statystyk pulpitu komisji oraz generuje strukturę menu
bocznego dla poszczególnych ról użytkownika.
"""
from collections import Counter, defaultdict
from datetime import date as calendar_date, datetime
import io
import logging
from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError as DrfValidationError

from admissions import api as api_views, editorial, services
from admissions.content import FACULTY_IMAGES, IMAGES
from admissions.domain import RuleError
from admissions.models import (
    AcademicAverage, AllowedProfession, AllowedSubject, Application, Campaign,
    CandidateContact, CandidateIdentity, Diploma, Document, Faculty, Offer,
    ProfileDocument, ProfilePhoto, Publication, Residence,
)
from portable import config as portable_config


FACULTY_COLORS = [
    ('WA', '#B65B3A'), ('WIiM', '#00679C'), ('WIEiK', '#1A7C6B'), ('WILiT', '#8A632B'),
    ('WIMiF', '#5E4B8B'), ('WIŚiE', '#3A8247'), ('WIiTCh', '#A83F66'), ('WM', '#2A548A'),
]

STATUS_TONES = {
    'draft': 'muted',
    'submitted': 'info',
    'correction': 'warn',
    'verified': 'teal',
    'qualified': 'purple',
    'confirmed': 'success',
    'waitlist': 'warn',
    'expired': 'danger',
    'rejected': 'danger',
    'withdrawn': 'muted',
    'canceled': 'danger',
}

DEGREES = [('I', 'I stopień'), ('II', 'II stopień'), ('PG', 'Podyplomowe')]
MODES = [('S', 'Stacjonarne'), ('N', 'Niestacjonarne')]


def fmt_dt(value):
    """Formatuje datę z godziną w lokalnej strefie czasowej do postaci „DD.MM.RRRR, GG:MM”."""
    if not value:
        return '—'
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return timezone.localtime(value).strftime('%d.%m.%Y, %H:%M')


def fmt_date(value):
    """Formatuje samą datę kalendarzową do polskiego zapisu „DD.MM.RRRR”."""
    if not value:
        return '—'
    if isinstance(value, str):
        value = calendar_date.fromisoformat(value[:10])
    return value.strftime('%d.%m.%Y')


def fmt_km(value):
    """Formatuje odległość w kilometrach z polskim przecinkiem dziesiętnym (np. „12,50 km”)."""
    if value is None:
        return '—'
    return f'{float(value):.2f}'.replace('.', ',') + ' km'


def error_text(exc):
    """Przekształca wyjątki domenowe, walidacyjne i bazodanowe na czytelny komunikat dla użytkownika."""
    if isinstance(exc, (RuleError, PermissionDenied)):
        return str(exc)
    if isinstance(exc, DrfValidationError):
        detail = exc.detail
        if isinstance(detail, list):
            return ' '.join(str(x) for x in detail)
        if isinstance(detail, dict):
            return ' '.join(str(v[0] if isinstance(v, list) else v) for v in detail.values())
        return str(detail)
    if isinstance(exc, DjangoValidationError):
        return ' '.join(exc.messages)
    if isinstance(exc, ObjectDoesNotExist):
        return 'Nie znaleziono wskazanego rekordu.'
    if isinstance(exc, IntegrityError):
        return 'Operacja narusza spójność danych lub rekord już istnieje. Odśwież widok.'
    logging.getLogger('web').exception('Unhandled web portal error')
    return 'Wystąpił nieoczekiwany błąd serwera. Odśwież stronę i spróbuj ponownie.'


def status_tone(status):
    """Mapuje kod statusu zgłoszenia na nazwę stylu kolorystycznego etykiety (chipa) w interfejsie."""
    return STATUS_TONES.get(status, 'muted')


def make_qr_svg(text):
    """Generuje wektorowy kod QR w formacie SVG (używany m.in. przy aktywacji weryfikacji 2FA/TOTP)."""
    if not text:
        return ''
    try:
        import segno
        qr = segno.make(text, error='m')
        buf = io.BytesIO()
        qr.save(buf, kind='svg', scale=5, border=2, dark='#062B55', light='#FFFFFF', xmldecl=False)
        return buf.getvalue().decode('utf-8')
    except Exception:
        return ''


def _decorate_offer(item):
    default_img = FACULTY_IMAGES.get(item['faculty'], 'kampus-pk.jpg')
    item['image'] = item.get('image') or default_img
    item['image_url'] = item.get('image_url') or editorial.image_url(item['image'], default_img)
    item['image_credit'] = IMAGES.get(item['image'], ('', ''))
    item['application_end_fmt'] = fmt_dt(item['application_end'])
    item['round_end_fmt'] = fmt_dt(item['round_end'])
    return item


def catalog_offers(campaign, *, offer_ids=None, program_degree=None):
    """Pobiera oferty kierunków dla wskazanej edycji i uzupełnia je o ilustracje oraz sformatowane terminy."""
    rows = api_views.catalog_rows_for_campaign(campaign, offer_ids=offer_ids, program_degree=program_degree)
    return [_decorate_offer(item) for item in rows]


def group_catalog(offers):
    """Grupuje oferty według pary (program_id, degree), aby jedna karta prezentowała kierunek z przełącznikiem trybu S/N (F03)."""
    grouped = {}
    order = []
    for offer in offers:
        key = (offer['program_id'], offer['degree'])
        if key not in grouped:
            grouped[key] = {
                'program_id': offer['program_id'],
                'name': offer['name'],
                'faculty': offer['faculty'],
                'faculty_name': offer['faculty_name'],
                'color': offer['color'],
                'partners': offer['partners'],
                'degree': offer['degree'],
                'degree_label': offer['degree_label'],
                'description': offer['description'],
                'image': offer['image'],
                'image_url': offer['image_url'],
                'image_credit': offer['image_credit'],
                'story': offer['story'],
                'illustrative': offer['illustrative'],
                'variants': [],
            }
            order.append(key)
        grouped[key]['variants'].append(offer)
    for g in grouped.values():
        g['variants'].sort(key=lambda v: (0 if v['mode'] == 'S' else 1, v['id']))
    return [grouped[k] for k in order]


def threshold_data(campaign, degree='I', mode=''):
    """Zwraca zestawienie historycznych i bieżących progów punktowych dla wybranego stopnia i trybu studiów."""
    return api_views.thresholds_rows_for_campaign(campaign, degree=degree, mode=mode)


def _decorate_application(app, photo, has_pesel, *, include_preview=True):
    item = api_views.application_data(app, photo, has_pesel, include_preview=include_preview)
    item['tone'] = status_tone(item['status'])
    item['submitted_fmt'] = fmt_dt(item['submitted_at'])
    item['sworn_fmt'] = fmt_dt(item['sworn_at'])
    item['card_valid_from_fmt'] = fmt_date(item['card_valid_from'])
    item['card_valid_until_fmt'] = fmt_date(item['card_valid_until'])
    return item


def filtered_applications(user, campaign, *, app_ids=None, status='', mode='', q=''):
    """Buduje zapytanie o zgłoszenia z zachowaniem izolacji ról (kandydat widzi swoje, komisja — złożone)."""
    apps = Application.objects.order_by('-created_at', '-id')
    if not campaign or not user:
        return apps.none()
    apps = apps.filter(offer__campaign=campaign)
    if user.role == 'candidate':
        apps = apps.filter(candidate=user)
    else:
        # Robocze szkice pozostają prywatne dla kandydata aż do momentu złożenia wniosku.
        apps = apps.exclude(status='draft')
    if app_ids is not None:
        apps = apps.filter(pk__in=app_ids)
    if status:
        apps = apps.filter(status=status)
    if mode:
        apps = apps.filter(offer__mode=mode)
    if q:
        for token in q.strip().split():
            apps = apps.filter(
                Q(candidate__first_name__icontains=token)
                | Q(candidate__last_name__icontains=token)
                | Q(candidate__email__icontains=token)
                | Q(offer__program__name__icontains=token)
            )
    return apps


def user_applications(user, campaign, *, app_ids=None, status='', mode='', q='', include_preview=True):
    """Pobiera pełne dane zgłoszeń z danej edycji (dla kandydata wyłącznie własne)."""
    latest_rankings = api_views.current_round_rankings()
    apps = list(filtered_applications(user, campaign, app_ids=app_ids, status=status, mode=mode, q=q)
                .select_related('candidate', 'offer__program__faculty', 'offer__campaign', 'offer__stats', 'round', 'oath_photo')
                .prefetch_related(Prefetch('documents', Document.objects.order_by('kind', '-revision')),
                                  Prefetch('ranking_entries', latest_rankings, to_attr='latest_rankings')))
    if not apps:
        return []
    photo_users = {app.candidate_id for app in apps}
    photos = {p.user_id: p for p in (ProfilePhoto.objects.filter(user_id__in=photo_users)
                                     .order_by('user_id', '-version').distinct('user_id'))}
    identity_users = set(CandidateIdentity.objects.filter(user_id__in=photo_users).values_list('user_id', flat=True))
    return [
        _decorate_application(app, photos.get(app.candidate_id), app.candidate_id in identity_users, include_preview=include_preview)
        for app in apps
    ]


def single_application(user, app_id, *, include_preview=True):
    """Wczytuje i formatuje pojedyncze zgłoszenie bez skanowania całej edycji, z zachowaniem izolacji kandydata."""
    if not user:
        return None
    latest_rankings = api_views.current_round_rankings()
    qs = (Application.objects.filter(pk=app_id)
          .select_related('candidate', 'offer__program__faculty', 'offer__campaign', 'offer__stats', 'round', 'oath_photo')
          .prefetch_related(Prefetch('documents', Document.objects.order_by('kind', '-revision')),
                            Prefetch('ranking_entries', latest_rankings, to_attr='latest_rankings')))
    if user.role == 'candidate':
        qs = qs.filter(candidate=user)
    app = qs.first()
    if not app:
        return None
    photo = services.current_photo(app.candidate_id)
    has_pesel = CandidateIdentity.objects.filter(user_id=app.candidate_id).exists()
    return _decorate_application(app, photo, has_pesel, include_preview=include_preview)


def commission_dashboard_insights(campaign, offers):
    """Wyznacza metryki pulpitu i rankingu komisji przez lekkie agregacje SQL (bez pełnego skanowania zgłoszeń)."""
    if not campaign:
        return {
            'candidates': 0, 'applications': 0, 'pending': 0, 'qualified': 0, 'confirmed': 0,
            'by_offer': {}, 'top_programs': [],
            'round_rows': [{'label': lbl, 'r1': 0, 'r2': 0, 'r3': 0 if code == 'I' else '—'} for code, lbl in DEGREES],
        }
    base = Application.objects.filter(offer__campaign=campaign, submitted_at__isnull=False)
    totals = {r['status']: r['c'] for r in base.values('status').annotate(c=Count('id'))}
    by_offer = {r['offer_id']: r['c'] for r in base.values('offer_id').annotate(c=Count('id'))}
    round_counts = {(r['offer__degree'], r['round__number']): r['c']
                    for r in base.values('offer__degree', 'round__number').annotate(c=Count('id'))}
    candidates = base.values('candidate_id').distinct().count()
    by_name = Counter()
    colors = {}
    for offer in offers:
        by_name[offer['name']] += by_offer.get(offer['id'], 0)
        colors[offer['name']] = offer['color']
    top_raw = [(name, count) for name, count in by_name.most_common(6) if count]
    top_max = top_raw[0][1] if top_raw else 1
    top_programs = [{'name': name, 'count': count, 'pct': round(count * 100 / top_max), 'color': colors[name]}
                    for name, count in top_raw]
    round_rows = [
        {'label': label, 'r1': round_counts.get((code, 1), 0), 'r2': round_counts.get((code, 2), 0),
         'r3': round_counts.get((code, 3), 0) if code == 'I' else '—'}
        for code, label in DEGREES
    ]
    return {
        'candidates': candidates,
        'applications': sum(totals.values()),
        'pending': totals.get('submitted', 0) + totals.get('correction', 0),
        'qualified': totals.get('qualified', 0),
        'confirmed': totals.get('confirmed', 0),
        'by_offer': by_offer,
        'top_programs': top_programs,
        'round_rows': round_rows,
    }


def candidate_profile_context(user):
    """Zbiera kompletny kontekst profilu kandydata (dane osobowe, adres, dokumenty, egzaminy i zdjęcie)."""
    from admissions import profiles
    photo = services.current_photo(user.id)
    identity = CandidateIdentity.objects.filter(user=user).first()
    residence = Residence.objects.filter(user=user).first()
    contact = CandidateContact.objects.filter(user=user).first()
    average = AcademicAverage.objects.filter(user=user).first()
    diploma = Diploma.objects.filter(user=user).first()
    docs = [api_views.profile_document_data(d) for d in profiles.latest_documents(user)]
    docs_by_kind = {d['kind']: d for d in docs}
    return {
        'phone': contact.phone if contact else '',
        'portfolio_url': contact.portfolio_url if contact else '',
        'notification_email': contact.notification_email if contact else '',
        'average': str(average.value) if average else '',
        'diploma': diploma.title if diploma else '',
        'has_pesel': bool(identity),
        'photo': api_views.photo_data(photo),
        'complete': bool(identity and residence and contact and contact.phone),
        'address': {key: getattr(residence, key) if residence else '' for key in profiles.ADDRESS_FIELDS},
        'located': bool(residence and residence.latitude is not None),
        'distance': profiles.distance_km(residence.latitude, residence.longitude) if residence and residence.latitude is not None else None,
        'documents': docs,
        'docs_by_kind': docs_by_kind,
        'document_kinds': list(ProfileDocument.Kind.choices),
        'exams': list(user.exam_results.order_by('level', 'subject').values('subject', 'level', 'value')),
        'allowed_subjects': sorted(set(AllowedSubject.objects.values_list('subject', flat=True)) | {'matematyka'}),
        'allowed_professions': sorted(set(AllowedProfession.objects.values_list('name', flat=True))),
        'residence': residence,
    }


def demo_accounts(campaign):
    """Konta demonstracyjne wybierane na stronie logowania portalu (wyłącznie kandydat i komisja — nigdy administrator)."""
    if not campaign or campaign.demo_clock is None:
        return []
    return [
        ('kandydat@demo.local', 'Anna • kandydatka'),
        ('przyjety@demo.local', 'Michał • przyjęcie i ślubowanie'),
        ('rezerwa@demo.local', 'Klara • lista rezerwowa'),
        ('odrzucony@demo.local', 'Jan • odrzucony wniosek'),
        ('bezpotwierdzenia@demo.local', 'Oskar • brak potwierdzenia'),
        ('komisja@demo.local', 'Maria • komisja rekrutacyjna'),
    ]


def demo_password_value():
    """Odczytuje wspólne hasło kont demonstracyjnych ze zmiennej środowiskowej lub konfiguracji przenośnej."""
    import os
    env_pw = os.environ.get('PK_DEMO_PASSWORD', '').strip()
    if env_pw:
        return env_pw
    # W środowisku chmurowym nie sięgamy po lokalną konfigurację przenośną, jeśli hasło demo nie jest ustawione.
    if os.environ.get('PK_CLOUD', '').strip().lower() in ('1', 'true', 'yes'):
        return ''
    try:
        return portable_config().get('demo_password', '')
    except Exception:
        return ''


def nav_sections_for_role(role, unread=0):
    """Zwraca strukturę sekcji nawigacji bocznej dopasowaną do roli użytkownika (kandydat, komisja lub gość)."""
    if role == 'candidate':
        return [
            ('Rekrutacja', [
                ('dashboard', 'Pulpit', '/pulpit', 0),
                ('catalog', 'Kierunki studiów', '/kierunki', 0),
                ('applications', 'Moje zgłoszenia', '/zgloszenia', 0),
                ('timeline', 'Harmonogram', '/harmonogram', 0),
                ('thresholds', 'Progi rekrutacyjne', '/progi', 0),
                ('profile', 'Mój profil', '/profil', 0),
                ('housing', 'Akademiki', '/akademiki', 0),
                ('notifications', 'Powiadomienia', '/powiadomienia', unread),
                ('faq', 'FAQ i kontakt', '/faq', 0),
            ]),
            ('Poznaj uczelnię', [
                ('discover', 'Odkryj PK', '/odkryj', 0),
                ('lecturers', 'Poznaj wykładowców', '/wykladowcy', 0),
                ('campus', 'Życie na PK', '/zycie-na-pk', 0),
                ('krakow', 'Poznaj Kraków', '/krakow', 0),
            ]),
        ]
    if role == 'commission':
        return [
            ('Panel komisji', [
                ('commission_dashboard', 'Pulpit rekrutacji', '/komisja/pulpit', 0),
                ('commission_review', 'Weryfikacja zgłoszeń', '/komisja/weryfikacja', 0),
                ('commission_offers', 'Kierunki i listy', '/komisja/kierunki', 0),
                ('commission_ranking', 'Ranking na żywo', '/komisja/ranking', 0),
                ('commission_support', 'Rozmowy z kandydatami', '/komisja/rozmowy', 0),
                ('timeline', 'Harmonogram', '/harmonogram', 0),
                ('thresholds', 'Progi rekrutacyjne', '/progi', 0),
                ('commission_housing', 'Akademiki', '/komisja/akademiki', 0),
                ('lecturers', 'Poznaj wykładowców', '/wykladowcy', 0),
            ]),
        ]
    return [
        ('Dla kandydatów', [
            ('discover', 'Odkryj PK', '/odkryj', 0),
            ('catalog', 'Kierunki studiów', '/kierunki', 0),
            ('timeline', 'Harmonogram', '/harmonogram', 0),
            ('thresholds', 'Progi rekrutacyjne', '/progi', 0),
            ('faq', 'FAQ i kontakt', '/faq', 0),
            ('campus', 'Życie na PK', '/zycie-na-pk', 0),
            ('lecturers', 'Poznaj wykładowców', '/wykladowcy', 0),
            ('krakow', 'Poznaj Kraków', '/krakow', 0),
        ]),
    ]


def nav_for_role(role, unread=0):
    """Zwraca spłaszczoną listę pozycji menu bocznego dla wskazanej roli użytkownika."""
    return [item for _, items in nav_sections_for_role(role, unread) for item in items]


def faculty_list():
    """Zwraca posortowaną alfabetycznie listę wydziałów PK wraz z ich kodami i kolorami wiodącymi."""
    return list(Faculty.objects.order_by('name').values('id', 'code', 'name', 'color'))
