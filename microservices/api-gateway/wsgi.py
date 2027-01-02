"""Punkt uruchomieniowy WSGI dla mikroserwisu bramy API (`pk-api-gateway`).

Wykorzystywany przez serwer Gunicorn w kontenerze Docker do wystawienia obiektu
`application` utworzonego w module `app.py`.
"""
from app import create_app

# Główna instancja aplikacji WSGI odbierająca ruch HTTP dla całego systemu.
application = create_app()
