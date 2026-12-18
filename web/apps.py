"""Konfiguracja aplikacji Django dla portalu webowego Rekrutacji PK."""
from django.apps import AppConfig


class WebConfig(AppConfig):
    name = 'web'
    verbose_name = 'Portal webowy Rekrutacji PK'
