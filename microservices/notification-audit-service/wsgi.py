"""Punkt wejścia WSGI dla mikroserwisu pk-notification-audit."""
from app import create_app

application = create_app()
