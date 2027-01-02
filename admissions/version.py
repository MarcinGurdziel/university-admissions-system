"""Centralne metadane wersji systemu Rekrutacja PK oraz identyfikator uczelni.

Stałe z tego pliku są wykorzystywane m.in. przez punkt kontrolny gotowości usługi (`/api/health`),
nagłówki odpowiedzi oraz komponenty integracyjne do jednoznacznego oznaczania instancji aplikacji.
"""

# Numer wersji usługi oraz jej etykieta wydania widoczna w diagnostyce i API.
VERSION = '1.0'
RELEASE = f'v{VERSION}'

# Stabilny identyfikator uczelni używany w metadanych systemu.
INSTITUTION_ID = 'pl.edu.pk'
