"""Prywatny komunikator między kandydatem a komisją rekrutacyjną.

Plik obsługuje wysyłanie wiadomości w indywidualnym wątku przypisanym do konta kandydata,
z zabezpieczeniem przed spamem, duplikatami oraz dostępem osób nieuprawnionych. Gdy komisja
odpowiada kandydatowi, system automatycznie zapisuje powiadomienie i planuje alert e-mail
przez `admissions/mailing.py`.
"""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from . import services
from .mailing import record_notifications
from .models import Notification, SupportMessage, User


@transaction.atomic
def send_message(sender, candidate_id, text):
    """Zapisuje wiadomość w prywatnym wątku kandydata, weryfikuje uprawnienia i powiadamia o odpowiedzi komisji."""
    if sender.role == User.Role.CANDIDATE and sender.pk != candidate_id:
        raise PermissionDenied('Możesz pisać tylko we własnej rozmowie.')
    if sender.role not in (User.Role.CANDIDATE, User.Role.COMMISSION):
        raise PermissionDenied('Rozmowa jest dostępna dla kandydata i komisji.')
    body = text.strip()
    if not body or len(body) > 2000:
        raise ValidationError('Wpisz wiadomość zawierającą od 1 do 2000 znaków.')
    # Blokujemy oba konta w stałej kolejności klucza głównego (`order_by('pk')`), aby uniknąć zakleszczeń w bazie.
    members = {u.pk: u for u in User.objects.select_for_update(no_key=True)
               .filter(pk__in=(sender.pk, candidate_id)).order_by('pk')}
    candidate = members.get(candidate_id)
    if (not candidate or candidate.role != User.Role.CANDIDATE or not candidate.is_active
            or not members[sender.pk].is_active or members[sender.pk].role != sender.role):
        raise PermissionDenied('Ta rozmowa jest już niedostępna.')
    thread = candidate.support_thread
    if sender.role == User.Role.COMMISSION and not thread.exists():
        raise ValidationError('Komisja może odpowiadać na rozpoczęte rozmowy.')
    latest = thread.filter(sender=sender).order_by('-pk').first()
    # Krótka blokada 3-sekundowa chroni przed przypadkowym podwójnym kliknięciem i zalewaniem wątku.
    if latest and (timezone.now() - latest.created_at).total_seconds() < 3:
        if latest.body == body:
            return latest
        raise ValidationError('Odczekaj chwilę przed wysłaniem kolejnej wiadomości.')
    message = thread.create(sender=sender, body=body)
    services.audit(sender, 'support.message_sent', message.pk, candidate=candidate.pk)
    if sender.role == User.Role.COMMISSION:
        record_notifications([Notification(
            user=candidate, title='Komisja odpowiedziała',
            message='Odpowiedź czeka w sekcji „Rozmowa z komisją”.', destination=Notification.Destination.SUPPORT,
        )])
    return message
