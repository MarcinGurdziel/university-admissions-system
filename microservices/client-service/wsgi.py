"""Punkt uruchomieniowy WSGI dla mikroserwisu portalu webowego (`pk-web-client`).

Umożliwia serwerowi Gunicorn w kontenerze Docker uruchomienie aplikacji webowej
zdefiniowanej w module `app.py` bez bezpośredniego połączenia z bazą danych.
"""
from app import create_app

# Główna instancja aplikacji WSGI obsługująca strony HTML portalu kandydata.
application = create_app()
