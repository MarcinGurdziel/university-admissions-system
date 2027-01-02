"""Kolejka powiadomień wewnętrznych i asynchroniczna wysyłka krótkich alertów e-mail do kandydatów.

Plik dba o to, aby każde powiadomienie (o weryfikacji, wynikach, akademiku czy odpowiedzi komisji)
zostało najpierw bezpiecznie zapisane w bazie danych, a dopiero potem wysłane w tle przez SMTP —
dzięki czemu awaria poczty nie blokuje pracy użytkownika. Ze względów prywatności w treści e-maila
wysyłana jest wyłącznie informacja o nowym komunikacie bez wrażliwych szczegółów zgłoszenia.
"""
from contextlib import contextmanager
from datetime import timedelta
import logging
from threading import Event, Thread

from django.conf import settings
from django.core.mail import send_mail
from django.db import close_old_connections, connections, transaction
from django.utils import timezone

from .models import CandidateContact, EmailDelivery, Notification

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5


@transaction.atomic
def record_notifications(notifications):
    """Zapisuje zbiorczo powiadomienia w aplikacji i dodaje zlecenia wysyłki e-mail dla chętnych kandydatów."""
    rows = Notification.objects.bulk_create(notifications, batch_size=250)
    if settings.PK_MAIL_ENABLED and rows:
        # Kopie e-mail trafiają wyłącznie do aktywnych kont, które w profilu podały adres do powiadomień.
        addresses = dict(CandidateContact.objects.filter(user_id__in={n.user_id for n in rows}, user__is_active=True)
                         .exclude(notification_email='').values_list('user_id', 'notification_email'))
        EmailDelivery.objects.bulk_create([
            EmailDelivery(notification=row, recipient=addresses[row.user_id]) for row in rows if row.user_id in addresses
        ], batch_size=250)


@transaction.atomic
def deliver_next():
    """Pobiera jedno gotowe zlecenie z kolejki e-mail, weryfikuje aktualną zgodę odbiorcy i wysyła wiadomość."""
    # `skip_locked=True` pozwala bezpiecznie przetwarzać kolejkę bez blokowania innych procesów serwera.
    delivery = (EmailDelivery.objects.select_for_update(skip_locked=True, of=('self',))
                .select_related('notification')
                .filter(state=EmailDelivery.State.PENDING, available_at__lte=timezone.now())
                .order_by('available_at', 'pk').first())
    if not delivery:
        return False
    notice = delivery.notification
    # Przed samą wysyłką upewniamy się, że kandydat w międzyczasie nie usunął lub nie zmienił adresu powiadomień.
    still_requested = CandidateContact.objects.filter(
        user_id=notice.user_id, user__is_active=True, notification_email=delivery.recipient
    ).exists()
    if not still_requested:
        delivery.state = EmailDelivery.State.CANCELLED
    else:
        delivery.attempts += 1
        try:
            sent = send_mail(
                f'Rekrutacja PK — {notice.title}',
                'Masz nowe powiadomienie. Otwórz zakładkę „Powiadomienia” w aplikacji Rekrutacja PK, aby przeczytać szczegóły.',
                None, [delivery.recipient],
            )
            if not sent:
                raise OSError('SMTP did not accept the message')
        except (OSError, ValueError) as error:
            log.warning('E-mail delivery %s failed (%s).', delivery.pk, type(error).__name__)
            if delivery.attempts >= MAX_ATTEMPTS:
                delivery.state = EmailDelivery.State.FAILED
            else:
                # Wykładnicze opóźnienie ponowień (30 s, 60 s, 120 s, 240 s) chroni serwer pocztowy przed zalaniem.
                delay = 30 * 2 ** (delivery.attempts - 1)
                delivery.available_at = timezone.now() + timedelta(seconds=delay)
        else:
            delivery.state = EmailDelivery.State.SENT
    delivery.save(update_fields=['attempts', 'state', 'available_at'])
    return True


def dispatch(stop):
    """Pętla wątku roboczego przetwarzającego kolejkę e-mail aż do ustawienia zdarzenia zatrzymania."""
    try:
        while not stop.is_set():
            close_old_connections()
            try:
                found = deliver_next()
            except Exception:
                log.exception('E-mail queue unavailable.')
                stop.wait(10)
            else:
                if not found:
                    stop.wait(3)
    finally:
        connections.close_all()


@contextmanager
def email_dispatcher():
    """Menedżer kontekstu uruchamiający i czysto zatrzymujący wątek wysyłki e-mail w czasie życia serwera."""
    if not settings.PK_MAIL_ENABLED:
        yield
        return
    stop = Event()
    worker = Thread(target=dispatch, args=(stop,), daemon=True, name='pk-mail')
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(timeout=settings.EMAIL_TIMEOUT + 1)
