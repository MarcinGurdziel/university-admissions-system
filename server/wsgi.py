"""Punkt uruchomieniowy WSGI głównego serwera Django dla wdrożeń produkcyjnych.

Udostępnia standardowy obiekt `application`, z którego korzystają serwery produkcyjne
(Gunicorn w kontenerze `pk-admissions-core`, Waitress oraz Cheroot) do obsługi zapytań HTTP.
Łączy się bezpośrednio z ustawieniami w `server/settings.py`.
"""
import os
from django.core.wsgi import get_wsgi_application

# Ustawienie modułu konfiguracji Django i utworzenie głównego obiektu WSGI aplikacji.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'server.settings')
application = get_wsgi_application()
