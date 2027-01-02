"""Zarządzanie ofertą kierunków: propozycje pokrewnych kierunków oraz planowanie warunków naboru.

Plik obsługuje dwie ważne funkcje systemu Rekrutacja PK: podpowiada kandydatowi podobne
kierunki (np. gdy szuka alternatywy lub znajduje się na liście rezerwowej) oraz pozwala komisji
i administratorom dodawać lub zmieniać parametry ofert (limity, opłaty, przedmioty) wyłącznie
przed rozpoczęciem pierwszej tury naboru. Łączy się z warstwą API (`api.py`) i usługami (`services.py`).
"""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .domain import number
from .models import AllowedProfession, AllowedSubject, Campaign, Faculty, Offer, Program
from .services import audit, current_campaign, locked_offer, require_staff


def related_offers(source, candidate=None):
    """Wyszukuje do trzech pokrewnych ofert na podstawie wspólnych kwalifikacji, przedmiotów lub wydziału."""
    # Gdy przeglądana oferta pochodzi z archiwalnej edycji, propozycje szukamy już w aktualnym naborze.
    campaign = current_campaign() if source.campaign.closed else source.campaign
    if not campaign or campaign.closed:
        return []
    now = campaign.now()
    round_ = campaign.rounds.filter(degree=source.degree, application_end__gt=now).order_by('start').first()
    if not round_:
        return []

    peers = (campaign.offers.filter(degree=source.degree, state='open').exclude(program=source.program)
             .select_related('program__faculty'))
    if getattr(candidate, 'role', None) == 'candidate':
        # Nie proponujemy ponownie kierunków, na które ten kandydat już złożył zgłoszenie.
        applied = candidate.applications.filter(offer__campaign=campaign, offer__degree=source.degree).values('offer__program_id')
        peers = peers.exclude(program_id__in=applied)

    professions, subjects = set(), set()
    if source.degree == 'I':
        professions = set(source.allowed_professions.values_list('name', flat=True))
        subjects = set(source.allowed_subjects.values_list('subject', flat=True)) - {'matematyka'}
        peers = peers.prefetch_related('allowed_professions', 'allowed_subjects')
    by_profession, by_subject, by_faculty = [], [], []
    for offer in peers:
        shared_professions = sorted(professions.intersection(p.name for p in offer.allowed_professions.all())) if professions else []
        shared_subjects = sorted(subjects.intersection(s.subject for s in offer.allowed_subjects.all())) if subjects else []
        if shared_professions:
            by_profession.append((offer, 'Wspólne kwalifikacje zawodowe', shared_professions))
        elif shared_subjects:
            by_subject.append((offer, 'Wspólne przedmioty rozszerzone', shared_subjects))
        elif offer.program.faculty_id == source.program.faculty_id:
            by_faculty.append((offer, 'Ten sam wydział', []))

    # Priorytet dopasowania: najpierw wspólne zawody technika, potem rozszerzenia maturalne, na końcu ten sam wydział.
    choices = sorted(by_profession or by_subject or by_faculty, key=lambda row: (
        -len(row[2]), row[0].mode != source.mode, row[0].program.name.casefold(), row[0].pk,
    ))
    opens_later = now < round_.start
    date = timezone.localtime(round_.start if opens_later else round_.application_end)
    registration = f"Zapisy {'od' if opens_later else 'do'} {date:%d.%m.%Y, %H:%M}"
    hits = {}
    for offer, reason, shared in choices:
        hits.setdefault(offer.program_id, {
            'id': offer.pk, 'name': offer.program.name, 'mode_label': offer.get_mode_display(),
            'faculty': offer.program.faculty.code, 'color': offer.program.faculty.color,
            'reason': reason, 'shared': shared, 'registration': registration,
        })
        if len(hits) == 3:
            break
    return list(hits.values())


def planning_open(campaign, degree):
    """Sprawdza, czy dla danego stopnia nie rozpoczęła się jeszcze pierwsza tura w otwartej edycji."""
    return not campaign.closed and any(round_.number == 1 and round_.degree == degree and campaign.now() < round_.start
                                       for round_ in campaign.rounds.all())


def _choices(data, key, existing, legal):
    values = data.get(key, existing)
    if not isinstance(values,list) or len(values) > 100 or any(not isinstance(x,str) or x not in legal for x in values):
        raise ValidationError('Wybierz pozycje z katalogu rozszerzeń i kwalifikacji.')
    return sorted(set(values))


def save_terms(offer, data):
    """Waliduje i zapisuje parametry oferty (limity, opłaty, czesne, portfolio, przedmioty i zawody)."""
    minimum = number(data.get('minimum',offer.minimum),1,2000)
    capacity = number(data.get('capacity',offer.capacity),minimum,2000)
    if minimum != int(minimum) or capacity != int(capacity):
        raise ValidationError('Minimum uruchomienia i limit miejsc muszą być liczbami całkowitymi.')
    offer.minimum, offer.capacity = int(minimum), int(capacity)
    offer.fee = number(data.get('fee',offer.fee),1,10000)
    paid = offer.mode == 'N' or offer.degree == 'PG'
    offer.tuition_per_semester = number(data.get('tuition',offer.tuition_per_semester),1,100000) if paid else None
    offer.portfolio_required = data.get('portfolio_required',offer.portfolio_required)
    offer.portfolio_bonus = offer.degree == 'I' and data.get('portfolio_bonus',offer.portfolio_bonus)
    subjects = professions = []
    if offer.degree == 'I':
        current_subjects = list(offer.allowed_subjects.values_list('subject',flat=True)) if offer.pk else []
        current_professions = list(offer.allowed_professions.values_list('name',flat=True)) if offer.pk else []
        subjects = _choices(data,'subjects',current_subjects,set(AllowedSubject.objects.values_list('subject',flat=True)))
        professions = _choices(data,'professions',current_professions,set(AllowedProfession.objects.values_list('name',flat=True)))
        if not (subjects or professions):
            raise ValidationError('Wybierz co najmniej jedno rozszerzenie lub kwalifikację technika.')
    offer.save()
    offer.allowed_subjects.exclude(subject__in=subjects).delete()
    offer.allowed_professions.exclude(name__in=professions).delete()
    AllowedSubject.objects.bulk_create([AllowedSubject(offer=offer,subject=x) for x in subjects],ignore_conflicts=True)
    AllowedProfession.objects.bulk_create([AllowedProfession(offer=offer,name=x) for x in professions],ignore_conflicts=True)
    return offer


@transaction.atomic
def configure_offer(user, data):
    """Aktualizuje parametry istniejącej oferty w fazie planowania (przed pierwszym zgłoszeniem)."""
    require_staff(user)
    offer = locked_offer(data['offer_id'])
    if not planning_open(offer.campaign,offer.degree) or offer.applications.exists():
        raise ValidationError('Parametry oferty zapiszesz przed rozpoczęciem pierwszej tury i złożeniem pierwszego zgłoszenia.')
    save_terms(offer,data)
    audit(user,'offer.configured',offer.id,capacity=offer.capacity,fee=str(offer.fee))
    return offer


@transaction.atomic
def create_offer(user, data):
    """Tworzy nową ofertę (i opcjonalnie nowy kierunek) przed startem pierwszej tury danego stopnia."""
    require_staff(user)
    campaign = Campaign.objects.select_for_update().get(pk=data['campaign_id'])
    faculty = Faculty.objects.get(pk=data['faculty_id'])
    degree, mode = data.get('degree'), data.get('mode')
    if degree not in ['I','II','PG'] or mode not in ['S','N'] or degree == 'PG' and mode != 'N':
        raise ValidationError('Wybierz stopień i tryb właściwe dla oferty.')
    if not planning_open(campaign,degree):
        raise ValidationError('Ofertę można dodać przed rozpoczęciem pierwszej tury danego stopnia.')
    name = ' '.join(str(data.get('name','')).split())
    description = str(data.get('description','')).strip()
    if not name or len(name) > 200 or len(description) > 3000:
        raise ValidationError('Podaj nazwę kierunku i opis do 3000 znaków.')
    program = Program.objects.filter(faculty=faculty,name__iexact=name).first()
    if not program:
        if not description:
            raise ValidationError('Dodaj krótki opis nowego kierunku.')
        program = Program.objects.create(faculty=faculty,name=name,description=description,illustrative=True)
    if Offer.objects.filter(campaign=campaign,program=program,degree=degree,mode=mode).exists():
        raise ValidationError('Taką ofertę już utworzono w tej edycji.')
    default_minimum = 20 if degree == 'I' else 10
    offer = Offer(campaign=campaign,program=program,degree=degree,mode=mode,capacity=30,minimum=default_minimum,
                  photo_required=True,rule_version='2027.2')
    save_terms(offer,data)
    audit(user,'offer.created',offer.id,campaign=campaign.id,degree=degree,mode=mode)
    return offer
