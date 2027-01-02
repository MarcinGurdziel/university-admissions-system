"""Obsługa sesji logowania (tokeny Bearer) oraz ochrona formularzy przed nadmierną liczbą prób.

Ten plik odpowiada za bezpieczeństwo dostępu do API systemu Rekrutacja PK: wystawia czasowe
sesje po zalogowaniu i sprawdza ich ważność przy każdym kolejnym żądaniu. Ze względów
bezpieczeństwa w bazie PostgreSQL przechowywany jest wyłącznie skrót kryptograficzny (SHA-256)
tokenu, a próby logowania i rejestracji są limitowane według rzeczywistego adresu IP klienta.
"""
import hashlib
import secrets
from datetime import timedelta
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.throttling import AnonRateThrottle
from server.middleware import client_ip
from .models import Session


class ProxyAnonThrottle(AnonRateThrottle):
    """Ogranicza liczbę żądań niezalogowanych użytkowników na podstawie rzeczywistego IP zza serwera proxy."""
    def get_ident(self, request):
        """Wyznacza identyfikator klienta (adres IP) używany do zliczania limitu żądań."""
        return client_ip(request)


class LoginThrottle(ProxyAnonThrottle):
    """Stosuje zaostrzony limit częstotliwości dla logowania, rejestracji i odzyskiwania konta."""
    scope = 'login'


def issue_session(user):
    """Tworzy nową sesję logowania (ważną 4 godziny) i zapisuje w bazie wyłącznie jej skrót SHA-256."""
    raw = secrets.token_urlsafe(40)
    # Przy okazji logowania usuwamy wygasłe sesje tego użytkownika, aby nie zaśmiecały bazy.
    Session.objects.filter(user=user, expires_at__lt=timezone.now()).delete()
    Session.objects.create(user=user, key_hash=hashlib.sha256(raw.encode()).hexdigest(),
                           expires_at=timezone.now() + timedelta(hours=4))
    return raw


class SessionAuthentication(BaseAuthentication):
    """Sprawdza token w nagłówku `Authorization: Bearer ...` wobec aktywnych sesji w bazie danych."""
    def authenticate(self, request):
        """Rozpoznaje zalogowanego użytkownika na podstawie ważnego tokenu sesji i aktywności konta."""
        auth = request.headers.get('Authorization', '')
        if not auth:
            return None
        if not auth.startswith('Bearer ') or len(auth) > 200:
            raise AuthenticationFailed('Niepoprawna sesja.')
        # Porównujemy skrót tokenu z zapisem w bazie, aby nawet wyciek tabeli sesji nie ujawniał aktywnych kluczy.
        digest = hashlib.sha256(auth[7:].encode()).hexdigest()
        session = Session.objects.select_related('user').filter(key_hash=digest, expires_at__gt=timezone.now(), user__is_active=True).first()
        if not session:
            raise AuthenticationFailed('Sesja wygasła. Zaloguj się ponownie.')
        return session.user, session

    def authenticate_header(self, request):
        """Zwraca schemat uwierzytelniania (`Bearer`) dołączany do odpowiedzi HTTP 401."""
        return 'Bearer'
