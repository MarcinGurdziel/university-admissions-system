"""Standardowy punkt wejścia poleceń administracyjnych Django dla systemu Rekrutacja PK.

Pozwala administratorom i potokom CI/CD uruchamiać migracje bazy danych, testy automatyczne,
wgrywanie danych demonstracyjnych oraz konfigurację ról PostgreSQL. Łączy się bezpośrednio
z konfiguracją w `server/settings.py`.
"""
import os
import sys

if __name__ == '__main__':
    # Wskazanie domyślnego modułu ustawień projektu przed uruchomieniem polecenia Django.
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'server.settings')
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
