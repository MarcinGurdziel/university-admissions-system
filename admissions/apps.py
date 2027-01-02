"""Konfiguracja głównego modułu rekrutacji w strukturze projektu Django.

Plik informuje framework Django o istnieniu aplikacji `admissions`, w której znajdują się
modele bazy danych, logika punktacji, API oraz panel rekrutacyjny. Jest ładowany automatycznie
podczas uruchamiania serwera na podstawie listy `INSTALLED_APPS`.
"""
from django.apps import AppConfig


class AdmissionsConfig(AppConfig):
    """Rejestruje aplikację `admissions` w konfiguracji uruchamianego projektu Django."""
    name = 'admissions'
