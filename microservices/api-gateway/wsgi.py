"""Punkt wejścia WSGI dla mikroserwisu pk-api-gateway."""
from app import create_app

application = create_app()
