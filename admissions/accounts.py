"""Zarządzanie ustawieniami konta użytkownika oraz administracyjna moderacja kont i zgłoszeń.

Plik odpowiada za zmianę motywu kolorystycznego i hasła przez użytkownika, a także za narzędzia
administratora: blokowanie/odblokowywanie kont oraz bezpieczne usuwanie lub wycofywanie zgłoszeń.
Wszystkie operacje moderacyjne zachowują historię rozstrzygnięć (nie pozwalają usunąć zamkniętych
lub opublikowanych zgłoszeń z archiwum) i zapisują ślad w dzienniku audytu (`admissions/services.py`).
"""
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from . import services
from .models import Application, Document, HousingApplication, ProfileDocument, Session, User


def directory_accounts():
    """Zwraca listę kont do katalogu administracyjnego, ukrywając masowo generowane konta techniczne demo."""
    return User.objects.exclude(email__startswith='synthetic').exclude(
        is_demo=True, email__startswith='demo.c', email__endswith='@demo.local',
    ).order_by('-is_active', 'role', 'email')


def set_theme(user, theme):
    """Zapisuje wybrany przez użytkownika motyw interfejsu (jasny lub ciemny) dla aktywnego konta."""
    if theme not in User.Theme.values:
        raise ValidationError('Wybierz jasny lub ciemny motyw.')
    if not User.objects.filter(pk=user.pk, is_active=True).update(theme=theme):
        raise PermissionDenied('Sesja została zakończona. Zaloguj się ponownie.')
    return theme


@transaction.atomic
def change_password(user, session_id, current, new, confirmation):
    """Zmienia hasło zalogowanego użytkownika po sprawdzeniu obecnego hasła i wylogowuje pozostałe sesje."""
    account = User.objects.select_for_update().get(pk=user.pk)
    if not account.is_active or not Session.objects.filter(pk=session_id, user=account).exists():
        raise PermissionDenied('Sesja została zakończona. Zaloguj się ponownie.')
    if not all(isinstance(value, str) and len(value) <= 1024 for value in (current, new, confirmation)):
        raise ValidationError('Podaj hasła o prawidłowej długości.')
    if not account.check_password(current):
        raise ValidationError('Podaj prawidłowe aktualne hasło.')
    if new != confirmation:
        raise ValidationError('Nowe hasło i powtórzenie muszą być identyczne.')
    if new == current:
        raise ValidationError('Podaj nowe hasło inne od aktualnego.')
    validate_password(new, account)
    account.set_password(new)
    account.save(update_fields=['password'])
    # Po zmianie hasła unieważniamy wszystkie inne urządzenia, pozostawiając aktywną wyłącznie bieżącą sesję.
    revoked, _ = Session.objects.filter(user=account).exclude(pk=session_id).delete()
    services.audit(account, 'account.password_changed', account.pk, revoked=revoked)


@transaction.atomic
def set_blocked(actor, account_id, blocked, reason):
    """Blokuje lub odblokowuje wskazane konto (z natychmiastowym unieważnieniem wszystkich jego sesji)."""
    services.require_staff(actor, admin=True)
    if actor.pk == account_id:
        raise ValidationError('Nie możesz zablokować własnego konta.')
    # Blokujemy konta w ustalonej kolejności ID (`order_by('pk')`), co zapobiega zakleszczeniom przy współbieżnych zmianach.
    members = {u.pk: u for u in User.objects.select_for_update(no_key=True)
               .filter(pk__in=(actor.pk, account_id)).order_by('pk')}
    current = members[actor.pk]
    if not current.is_active or current.role != User.Role.ADMIN:
        raise PermissionDenied('Sesja administratora została zakończona.')
    account = members.get(account_id)
    if account is None:
        raise User.DoesNotExist()
    if account.is_active == blocked:
        account.is_active = not blocked
        account.save(update_fields=['is_active'])
        # Zablokowane konto traci natychmiast wszystkie aktywne sesje logowania.
        revoked, _ = Session.objects.filter(user=account).delete()
        services.audit(
            actor, 'account.blocked' if blocked else 'account.unblocked', account.pk,
            reason=reason, revoked=revoked,
        )
    return account


def _delete_unreferenced_files(files):
    # Usuwamy fizyczne pliki dopiero, gdy nie wskazuje na nie żaden inny dokument w bazie danych.
    for file in files:
        if (file and not Document.objects.filter(file=file.name).exists()
                and not ProfileDocument.objects.filter(file=file.name).exists()):
            file.storage.delete(file.name)


@transaction.atomic
def remove_application(actor, candidate_id, app_id, reason):
    """Usuwa nieopublikowane zgłoszenie kandydata albo wycofuje je z zachowaniem historii rankingu."""
    services.require_staff(actor, admin=True)
    app = services.locked_application(app_id, actor, staff=True)
    if app.candidate_id != candidate_id:
        raise ValidationError('Wybrane zgłoszenie nie należy do tego konta.')
    # Zgłoszenia z zamkniętego naboru, po ślubowaniu lub powiązane z akademikiem są chronione jako archiwum.
    if (app.offer.campaign.closed or app.sworn_at
            or HousingApplication.objects.filter(enrollment=app).exists()):
        raise ValidationError('Zgłoszenie ma zamknięte rozstrzygnięcie i należy do archiwum rekrutacji.')
    # Jeśli zgłoszenie pojawiło się już na opublikowanej liście rankingowej, nie usuwamy rekordu — oznaczamy jako wycofane.
    if app.ranking_entries.exists():
        if app.status != Application.Status.WITHDRAWN:
            app.status = Application.Status.WITHDRAWN
            app.revision += 1
            app.save(update_fields=['status', 'revision'])
            services.audit(actor, 'application.withdrawn_by_admin', app.public_id, reason=reason)
        return 'withdrawn'

    documents = app.documents.all()
    if Document.objects.filter(reused_from__application=app).exclude(application=app).exists():
        raise ValidationError('Dokumenty tego zgłoszenia są częścią innego zgłoszenia. Zachowano historię.')
    documents.update(reused_from=None)
    files = [doc.file for doc in documents if doc.profile_source_id is None]
    documents.delete()
    ident = app.public_id
    app.delete()
    services.audit(actor, 'application.removed_by_admin', ident, candidate=candidate_id, reason=reason)
    # Fizyczne pliki z dysku usuwamy dopiero po udanym zatwierdzeniu transakcji w bazie danych (`on_commit`).
    transaction.on_commit(lambda: _delete_unreferenced_files(files), robust=True)
    return 'deleted'
