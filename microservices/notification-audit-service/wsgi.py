"""Punkt uruchomieniowy WSGI dla mikroserwisu powiadomień i audytu (`pk-notification-audit`).

Uruchamia aplikację z modułu `app.py` (wraz z konsumentem Apache Kafka w tle) pod kontrolą
serwera Gunicorn w kontenerze Docker.
"""
from app import create_app

# Główna instancja aplikacji WSGI obsługująca punkty końcowe /events/*.
application = create_app()
