"""Rejestruje aplikację Django odpowiadającą za portal webowy Rekrutacji PK.

Łączy widoki przeglądarkowe, szablony HTML oraz pliki statyczne portalu z głównym
projektem Django i logiką rekrutacyjną z modułu ``admissions``.
"""
from django.apps import AppConfig


class WebConfig(AppConfig):
    """Konfiguracja modułu portalu webowego w rejestrze aplikacji Django."""

    name = 'web'
    verbose_name = 'Portal webowy Rekrutacji PK'
