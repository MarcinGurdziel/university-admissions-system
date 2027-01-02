"""Relacyjny model danych całego systemu Rekrutacja PK przechowywany w bazie PostgreSQL.

Ten plik definiuje strukturę wszystkich tabel i ograniczeń integralności (klucze unikalne,
ograniczenia CHECK): od kont użytkowników, sesji, profilu kandydata i kontaktów w 6NF, przez
edycje, tury, oferty i zgłoszenia, aż po niezmienne publikacje list rankingowych, akademiki,
komunikator oraz dziennik audytu. Korzystają z niego niemal wszystkie pozostałe moduły projektu.
"""
import uuid
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q
from django.utils import timezone


class User(AbstractUser):
    """Konto użytkownika (kandydat, członek komisji lub administrator) z obsługą TOTP i kodu odzyskiwania."""
    class Role(models.TextChoices):
        CANDIDATE = 'candidate', 'Kandydat'
        COMMISSION = 'commission', 'Komisja rekrutacyjna'
        ADMIN = 'admin', 'Administrator'

    class Theme(models.TextChoices):
        LIGHT = 'light', 'Jasny'
        DARK = 'dark', 'Ciemny'

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.CANDIDATE)
    theme = models.CharField(max_length=5, choices=Theme.choices, default=Theme.LIGHT)
    recovery_hash = models.CharField(max_length=128, blank=True)
    totp_secret = models.CharField(max_length=64, blank=True)
    totp_pending = models.CharField(max_length=64, blank=True)
    totp_last_step = models.BigIntegerField(default=0)
    is_demo = models.BooleanField(default=False)

    class Meta(AbstractUser.Meta):
        constraints = [models.CheckConstraint(condition=Q(theme__in=('light', 'dark')), name='user_theme_option')]


class Session(models.Model):
    """Aktywna sesja tokenowa Bearer przechowywana wyłącznie jako skrót SHA-256."""
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    key_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()


class CandidateContact(models.Model):
    """Zapisywalny widok kompatybilności nad trzema niezależnymi tabelami faktów kontaktowych (6NF)."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    phone = models.CharField(max_length=30, blank=True)
    portfolio_url = models.URLField(max_length=500, blank=True)
    notification_email = models.EmailField(max_length=254, blank=True)

    class Meta:
        managed = False


class ContactAnchor(models.Model):
    """Kotwica tożsamości kontaktu w modelu 6NF łącząca opcjonalne fakty: telefon, portfolio i e-mail powiadomień."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)


class CandidatePhone(models.Model):
    """Pojedynczy fakt 6NF: niepusty numer telefonu kontaktowego kandydata."""
    contact = models.OneToOneField(ContactAnchor, primary_key=True, on_delete=models.CASCADE, db_column='user_id')
    value = models.CharField(max_length=30)

    class Meta:
        constraints = [models.CheckConstraint(condition=~Q(value=''), name='phone_fact_nonempty')]


class CandidatePortfolio(models.Model):
    """Pojedynczy fakt 6NF: niepusty adres HTTPS do portfolio kandydata."""
    contact = models.OneToOneField(ContactAnchor, primary_key=True, on_delete=models.CASCADE, db_column='user_id')
    value = models.URLField(max_length=500)

    class Meta:
        constraints = [models.CheckConstraint(condition=~Q(value=''), name='portfolio_fact_nonempty')]


class CandidateNotificationAddress(models.Model):
    """Pojedynczy fakt 6NF: niepusty adres e-mail do wysyłki powiadomień rekrutacyjnych."""
    contact = models.OneToOneField(ContactAnchor, primary_key=True, on_delete=models.CASCADE, db_column='user_id')
    value = models.EmailField(max_length=254)

    class Meta:
        constraints = [models.CheckConstraint(condition=~Q(value=''), name='notification_fact_nonempty')]


class CandidateIdentity(models.Model):
    """Unikalny numer PESEL kandydata (oddzielony od głównego profilu i chroniony ograniczeniem CHECK)."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    pesel = models.CharField(max_length=11, unique=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(pesel__regex=r'^[0-9]{11}$'), name='pesel_digits')]


class Residence(models.Model):
    """Adres zamieszkania kandydata oraz opcjonalna para współrzędnych WGS-84 do oceny wniosków o akademik."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    city = models.CharField(max_length=100)
    street = models.CharField(max_length=150, blank=True)
    building = models.CharField(max_length=20)
    apartment = models.CharField(max_length=20, blank=True)
    postal_code = models.CharField(max_length=6)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(Q(latitude__isnull=True, longitude__isnull=True) |
                       Q(latitude__isnull=False, longitude__isnull=False, latitude__gte=-90, latitude__lte=90,
                         longitude__gte=-180, longitude__lte=180)), name='residence_coordinate_pair')]


def profile_photo_path(instance, filename):
    """Wyznacza unikalną ścieżkę zapisu pliku zdjęcia lub dokumentu w folderze profilu użytkownika."""
    from pathlib import Path
    return f'profile/{instance.user_id}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}'


class ProfilePhoto(models.Model):
    """Wersjonowane zdjęcie profilowe kandydata współdzielone między zgłoszeniami i zamrażane przy ślubowaniu."""
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='profile_photos')
    version = models.PositiveIntegerField()
    file = models.FileField(upload_to=profile_photo_path)
    original_name = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(default=timezone.now)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='+', null=True, blank=True)

    class Meta:
        ordering = ['-version']
        constraints = [models.UniqueConstraint(fields=['user', 'version'], name='profile_photo_version')]


class ProfileDocument(models.Model):
    """Wersjonowany dokument w profilu kandydata (świadectwo, dyplom, portfolio, osiągnięcie) wielokrotnego użytku."""
    class Kind(models.TextChoices):
        EDUCATION = 'education', 'Świadectwo maturalne'
        DIPLOMA = 'diploma', 'Dyplom studiów'
        PORTFOLIO = 'portfolio', 'Portfolio'
        BONUS = 'bonus', 'Olimpiada lub inne osiągnięcie'
        QUALIFICATION = 'qualification', 'Dyplom technika'

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='profile_documents')
    kind = models.CharField(max_length=16, choices=Kind.choices)
    version = models.PositiveIntegerField()
    file = models.FileField(upload_to=profile_photo_path)
    original_name = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['kind', '-version']
        constraints = [models.UniqueConstraint(fields=['user', 'kind', 'version'], name='profile_document_version')]


class AcademicAverage(models.Model):
    """Średnia ocen ze studiów I stopnia (2,00–5,00) używana w rekrutacji na II stopień."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    value = models.DecimalField(max_digits=4, decimal_places=2)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(value__gte=2) & Q(value__lte=5), name='average_2_5')]


class Diploma(models.Model):
    """Tytuł zawodowy z ukończonych studiów wyższych (np. inżynier, licencjat, magister)."""
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    title = models.CharField(max_length=120)


class ExamResult(models.Model):
    """Pojedynczy wynik maturalny lub kwalifikacji technika (0–100%) w profilu kandydata."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='exam_results')
    subject = models.CharField(max_length=80)
    level = models.CharField(max_length=12, choices=[('basic', 'Podstawowy'), ('extended', 'Rozszerzony'), ('technical', 'Technik')])
    value = models.DecimalField(max_digits=5, decimal_places=2)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'subject', 'level'], name='one_exam_result'),
            models.CheckConstraint(condition=Q(value__gte=0) & Q(value__lte=100), name='exam_0_100'),
        ]


class Faculty(models.Model):
    """Wydział Politechniki Krakowskiej z krótkim kodem, nazwą i kolorem identyfikacyjnym."""
    code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=150)
    color = models.CharField(max_length=7)


class Program(models.Model):
    """Kierunek studiów przypisany do wydziału prowadzącego (i opcjonalnie wydziałów partnerskich)."""
    name = models.CharField(max_length=200)
    faculty = models.ForeignKey(Faculty, on_delete=models.PROTECT)
    partner_faculties = models.ManyToManyField(Faculty, related_name='joint_programs', blank=True)
    description = models.TextField()
    source = models.URLField(max_length=500, blank=True)
    illustrative = models.BooleanField(default=False)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['name', 'faculty'], name='program_faculty_name')]


class Campaign(models.Model):
    """Edycja rekrutacji z opcjonalnym zegarem demonstracyjnym (`demo_clock`) sterującym czasem symulacji."""
    name = models.CharField(max_length=100)
    start = models.DateTimeField()
    end = models.DateTimeField()
    demo_clock = models.DateTimeField(null=True, blank=True)
    closed = models.BooleanField(default=False)
    demo_scenario = models.CharField(max_length=40, blank=True)
    def now(self):
        """Zwraca aktualny czas obowiązujący w tej edycji (zegar demonstracyjny lub rzeczywisty czas serwera)."""
        return self.demo_clock or timezone.now()


class Round(models.Model):
    """Tura naboru dla wybranego stopnia studiów z wymuszoną kolejnością dat: start < koniec zapisów < koniec tury."""
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name='rounds')
    degree = models.CharField(max_length=2, choices=[('I', 'I stopień'), ('II', 'II stopień'), ('PG', 'Podyplomowe')])
    number = models.PositiveSmallIntegerField()
    start = models.DateTimeField()
    application_end = models.DateTimeField()
    end = models.DateTimeField()
    class Meta:
        constraints = [models.UniqueConstraint(fields=['campaign', 'degree', 'number'], name='one_round'),
                       models.CheckConstraint(condition=Q(start__lt=models.F('application_end')) & Q(application_end__lt=models.F('end')), name='round_dates')]
        ordering = ['degree', 'number']


class Offer(models.Model):
    """Konkretny wariant naboru (kierunek, stopień, tryb) wraz z limitami, opłatami i wersją reguł punktacji."""
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name='offers')
    program = models.ForeignKey(Program, on_delete=models.PROTECT)
    degree = models.CharField(max_length=2, choices=Round._meta.get_field('degree').choices)
    mode = models.CharField(max_length=2, choices=[('S', 'Stacjonarne'), ('N', 'Niestacjonarne')])
    capacity = models.PositiveIntegerField()
    minimum = models.PositiveIntegerField()
    fee = models.DecimalField(max_digits=8, decimal_places=2, default=85)
    tuition_per_semester = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    portfolio_required = models.BooleanField(default=False)
    portfolio_bonus = models.BooleanField(default=False)
    photo_required = models.BooleanField(default=False)
    state = models.CharField(max_length=12, default='open', choices=[('open', 'Nabór'), ('launched', 'Uruchomiono'), ('canceled', 'Nie uruchomiono')])
    rule_version = models.CharField(max_length=30, default='2027.1')
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['campaign', 'program', 'degree', 'mode'], name='unique_offer'),
            models.CheckConstraint(condition=Q(capacity__gte=models.F('minimum')) & Q(minimum__gt=0) & Q(fee__gt=0), name='offer_limits'),
            models.CheckConstraint(condition=~Q(degree='PG') | Q(mode='N'), name='postgraduate_part_time'),
            models.CheckConstraint(condition=Q(tuition_per_semester__isnull=True) | Q(tuition_per_semester__gt=0), name='positive_semester_tuition'),
        ]


class AllowedSubject(models.Model):
    """Przedmiot maturalny na poziomie rozszerzonym uwzględniany w punktacji danej oferty I stopnia."""
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='allowed_subjects')
    subject = models.CharField(max_length=80)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['offer', 'subject'], name='allowed_subject_unique')]


class AllowedProfession(models.Model):
    """Kwalifikacja zawodowa technika punktowana zamiennie z rozszerzeniem dla danej oferty I stopnia."""
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='allowed_professions')
    name = models.CharField(max_length=80)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['offer', 'name'], name='profession_unique')]


class Application(models.Model):
    """Zgłoszenie kandydata na ofertę z migawką danych wejściowych, licznikiem rewizji i statusem w cyklu tury."""
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Szkic'
        SUBMITTED = 'submitted', 'Do weryfikacji'
        CORRECTION = 'correction', 'Do uzupełnienia'
        VERIFIED = 'verified', 'Dokumenty zatwierdzone'
        REJECTED = 'rejected', 'Odrzucone'
        QUALIFIED = 'qualified', 'Oczekuje na potwierdzenie miejsca'
        WAITLIST = 'waitlist', 'Lista rezerwowa'
        CONFIRMED = 'confirmed', 'Potwierdzono miejsce'
        WITHDRAWN = 'withdrawn', 'Wycofano'
        EXPIRED = 'expired', 'Brak potwierdzenia — termin minął'
        CANCELED = 'canceled', 'Kierunek nieuruchomiony'
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    candidate = models.ForeignKey(User, on_delete=models.PROTECT, related_name='applications')
    offer = models.ForeignKey(Offer, on_delete=models.PROTECT, related_name='applications')
    round = models.ForeignKey(Round, on_delete=models.PROTECT)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(null=True)
    revision = models.PositiveIntegerField(default=1)
    input_snapshot = models.JSONField(default=dict)
    feedback = models.TextField(blank=True)
    bonus_claimed = models.BooleanField(default=False)
    bonus_approved = models.BooleanField(default=False)
    bonus_points = models.PositiveSmallIntegerField(default=0)
    bonus_category = models.CharField(max_length=40, blank=True)
    oath_photo = models.ForeignKey(ProfilePhoto, on_delete=models.PROTECT, related_name='student_cards', null=True, blank=True)
    sworn_at = models.DateTimeField(null=True, blank=True)
    student_number = models.CharField(max_length=40, unique=True, null=True, blank=True)
    portfolio_grade = models.CharField(max_length=12, default='none', choices=[('none', 'Nie oceniono'), ('accepted', 'Przyjęte'), ('excellent', 'Wyróżniające'), ('rejected', 'Odrzucone')])
    payment_approved = models.BooleanField(default=False)
    payment_amount = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    portfolio_url = models.URLField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='+', null=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['candidate', 'offer'], name='one_application_per_offer'),
                       models.CheckConstraint(condition=Q(bonus_points__lte=50), name='bonus_0_50')]
        indexes = [models.Index(fields=['offer', 'status', 'submitted_at'], name='application_queue'),
                   models.Index(fields=['candidate', '-created_at'], name='candidate_applications')]


def document_path(instance, filename):
    """Wyznacza unikalną ścieżkę zapisu pliku załącznika przypisanego do konkretnego zgłoszenia."""
    return f'{instance.application.public_id}/{uuid.uuid4().hex}{__import__("pathlib").Path(filename).suffix.lower()}'


class Document(models.Model):
    """Wersjonowany załącznik przypisany do zgłoszenia (świadectwo, opłata, portfolio, osiągnięcie, dyplom technika)."""
    application = models.ForeignKey(Application, on_delete=models.PROTECT, related_name='documents')
    kind = models.CharField(max_length=16, choices=[('education', 'Świadectwo / dyplom'), ('fee', 'Potwierdzenie przelewu'), ('photo', 'Zdjęcie kandydata'), ('portfolio', 'Portfolio'), ('bonus', 'Osiągnięcie'), ('qualification', 'Dyplom technika')])
    reused_from = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='copies')
    profile_source = models.ForeignKey(ProfileDocument, on_delete=models.PROTECT, null=True, blank=True)
    revision = models.PositiveIntegerField()
    file = models.FileField(upload_to=document_path)
    original_name = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(default=timezone.now)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['application', 'kind', 'revision'], name='document_revision')]


class Publication(models.Model):
    """Niezmienna, wersjonowana publikacja listy rankingowej dla oferty i tury (korekty tworzą nową wersję)."""
    offer = models.ForeignKey(Offer, on_delete=models.PROTECT, related_name='publications')
    round = models.ForeignKey(Round, on_delete=models.PROTECT)
    version = models.PositiveIntegerField(default=1)
    published_at = models.DateTimeField(default=timezone.now)
    author = models.ForeignKey(User, on_delete=models.PROTECT)
    reason = models.TextField(blank=True)
    cutoff = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    qualified_count = models.PositiveIntegerField()
    available_places = models.PositiveIntegerField()
    overflow = models.PositiveIntegerField(default=0)
    rule = models.JSONField()
    class Meta:
        constraints = [models.UniqueConstraint(fields=['offer', 'round', 'version'], name='publication_version')]


class RankingEntry(models.Model):
    """Pojedynczy niezmienny wpis na opublikowanej liście rankingowej z pełnym uzasadnieniem obliczeń."""
    publication = models.ForeignKey(Publication, on_delete=models.PROTECT, related_name='entries')
    application = models.ForeignKey(Application, on_delete=models.PROTECT, related_name='ranking_entries')
    rank = models.PositiveIntegerField()
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    decision = models.CharField(max_length=12)
    explanation = models.JSONField()
    class Meta:
        constraints = [models.UniqueConstraint(fields=['publication', 'application'], name='one_ranking_entry')]
        indexes = [models.Index(fields=['publication', 'rank'], name='ranking_order')]


class Notification(models.Model):
    """Powiadomienie widoczne w skrzynce użytkownika z opcjonalnym skrótem do powiązanej sekcji lub zgłoszenia."""
    class Destination(models.TextChoices):
        APPLICATION = 'application', 'Zgłoszenie'
        HOUSING = 'housing', 'Akademiki'
        SUPPORT = 'support', 'Kontakt z komisją'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=150)
    message = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    read = models.BooleanField(default=False)
    destination = models.CharField(max_length=16, choices=Destination.choices, blank=True)
    target_application = models.ForeignKey(Application, on_delete=models.SET_NULL, null=True, blank=True)
    target_campaign = models.ForeignKey(Campaign, on_delete=models.SET_NULL, null=True, blank=True)


class SupportMessage(models.Model):
    """Pojedyncza wiadomość w prywatnym wątku rozmowy między kandydatem a komisją rekrutacyjną."""
    candidate = models.ForeignKey(User, on_delete=models.PROTECT, related_name='support_thread')
    sender = models.ForeignKey(User, on_delete=models.PROTECT, related_name='support_messages')
    body = models.CharField(max_length=2000)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=['candidate', 'id'], name='support_thread_order')]


class EmailDelivery(models.Model):
    """Kolejka transakcyjnej wysyłki powiadomień e-mail z liczbą prób i terminem kolejnego ponowienia."""
    class State(models.TextChoices):
        PENDING = 'pending', 'Oczekuje'
        SENT = 'sent', 'Wysłano'
        CANCELLED = 'cancelled', 'Anulowano'
        FAILED = 'failed', 'Wysyłka nie powiodła się'

    notification = models.OneToOneField(Notification, on_delete=models.CASCADE)
    recipient = models.EmailField(max_length=254)
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=['state', 'available_at'], name='email_delivery_ready_idx')]


class Dormitory(models.Model):
    """Dom studencki Politechniki Krakowskiej (kod DS1–DS4, opis, liczba miejsc i lokalizacja na mapie)."""
    code = models.CharField(max_length=4, primary_key=True)
    name = models.CharField(max_length=50)
    address = models.CharField(max_length=150)
    description = models.TextField()
    seats = models.PositiveSmallIntegerField()
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)

    class Meta:
        ordering = ['code']
        constraints = [models.CheckConstraint(condition=Q(seats__gt=0), name='dorm_positive_seats')]


class HousingApplication(models.Model):
    """Wniosek o miejsce w domu studenckim z zapisaną odległością od kampusu, indeksem wyniku i wynikiem przydziału."""
    class Status(models.TextChoices):
        PENDING = 'pending', 'Wniosek złożony'
        AWARDED = 'awarded', 'Miejsce przyznane'
        RESERVE = 'reserve', 'Lista rezerwowa'
        INELIGIBLE = 'ineligible', 'Brak potwierdzonego przyjęcia'
        WITHDRAWN = 'withdrawn', 'Wniosek wycofany'

    candidate = models.ForeignKey(User, on_delete=models.PROTECT)
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name='housing_requests')
    preferred = models.ForeignKey(Dormitory, on_delete=models.PROTECT)
    allocated = models.ForeignKey(Dormitory, on_delete=models.PROTECT, related_name='allocations', null=True)
    enrollment = models.ForeignKey(Application, on_delete=models.PROTECT, null=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    distance_km = models.DecimalField(max_digits=7, decimal_places=2)
    score_index = models.DecimalField(max_digits=6, decimal_places=2, null=True)
    submitted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['candidate', 'campaign'], name='one_housing_request'),
            models.CheckConstraint(condition=Q(distance_km__gte=0), name='housing_distance_positive'),
            models.CheckConstraint(condition=(Q(status='awarded', allocated__isnull=False, enrollment__isnull=False) |
                                              (~Q(status='awarded') & Q(allocated__isnull=True))), name='housing_allocation_status'),
        ]
        indexes = [models.Index(fields=['campaign', 'status', '-distance_km'], name='housing_campaign_distance')]


class AuditEvent(models.Model):
    """Niezmienny dziennik zdarzeń (append-only) rejestrujący operacje domenowe i administracyjne."""
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True)
    action = models.CharField(max_length=80)
    entity = models.CharField(max_length=120)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now)
    class Meta:
        indexes = [models.Index(fields=['-created_at'], name='audit_recent')]


class OfferStats(models.Model):
    """Model odczytowy utrzymywany wyłącznie przez wyzwalacz PostgreSQL na tabeli zgłoszeń."""
    offer = models.OneToOneField(Offer, on_delete=models.CASCADE, primary_key=True, related_name='stats')
    applications = models.BigIntegerField(default=0)
    verified = models.BigIntegerField(default=0)
    confirmed = models.BigIntegerField(default=0)
    class Meta:
        db_table = 'pk_offer_stats'
