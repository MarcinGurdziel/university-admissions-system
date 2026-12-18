"""Punkt wejścia WSGI dla mikroserwisu pk-web-client."""
from app import create_app

application = create_app()
