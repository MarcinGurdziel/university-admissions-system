# Przewodnik po kodzie (Rekrutacja PK / SIR)

Krótka mapa projektu opisująca, za co odpowiada każdy folder i gdzie znajdują się poszczególne funkcje aplikacji.

Nazwy katalogów i plików pozostawiono po angielsku (zgodnie z konwencją Python/Django oraz dokumentacją projektową IO, ZBD i TO). Każdy plik źródłowy zawiera na początku polski opis swojego przeznaczenia oraz komentarze przy ważniejszych fragmentach logiki.

## 1. Układ głównych folderów

| Folder / pliki | Zakres odpowiedzialności | Warstwa / rola |
|---|---|---|
| Katalog główny (`start.py`, `Uruchom.bat`, `docker-compose.yml`) | Uruchamianie aplikacji lokalnej, serwera, połączeń sieciowych LAN/HTTPS, kopii zapasowych i stosu Docker. | Uruchamianie i administracja |
| `admissions/` | Logika biznesowa rekrutacji: punktacja z matury i średniej, zgłoszenia, tury, rankingi, akademiki, zarządzanie kontami, rozmowy z komisją, kolejka e-mail oraz publikacja zdarzeń Kafka. | Wspólny rdzeń systemu |
| `web/` | Portal przeglądarkowy: widoki stron, formularze, style CSS, tryb jasny/ciemny i mapy offline. | Gość, Kandydat, Komisja |
| `desktop/` | Aplikacja desktopowa PySide6 na Windows: panel administratora (zegar i etapy naboru, edycja treści CMS, konta, kopie zapasowe, kod QR i tunel HTTPS). | Administrator |
| `server/` | Konfiguracja Django, połączenie z PostgreSQL, obsługa plików statycznych (WhiteNoise), nagłówki bezpieczeństwa HTTP i główny routing URL. | Warstwa serwera WWW |
| `microservices/` | Cztery niezależne mikroserwisy (v2.0): brama wejściowa (`api-gateway`), portal kliencki bez dostępu do bazy (`client-service`), jądro w kontenerze (`admissions-service`) oraz serwis zdarzeń i audytu Kafka (`notification-audit-service`). | Wdrożenie kontenerowe Docker / Kafka |
| `database/` | Schemat bazy PostgreSQL (`schema.sql`: 41 tabel rdzenia + 3 tabele audytowe), 12 zapytań kontrolnych (`queries.sql`), model 6NF (`models/`, 204 fakty), benchmarki SQL oraz instrukcje DBA. | Baza danych / ZBD |
| `tools/` | Testy automatyczne (E2E, mikroserwisy, sieć, UI), generator konfiguracji nowej instancji (`provision_tenant.py`) i skrypt pakowania źródeł (`package_source.py`). | Testy i narzędzia |
| `architecture/` | Dokumentacja architektoniczna, decyzje ADR, opis mikroserwisów, cyklu życia, ryzyk oraz diagramy PlantUML. | Dokumentacja |
| `assets/` | Logo PK, zdjęcia kampusu i Krakowa, ikony, podkłady mapowe JSON oraz licencje zewnętrznych zasobów. | Zasoby statyczne |
| `.github/workflows/` | Konfiguracja potoku CI/CD w GitHub Actions (testy, `bandit`, `pip-audit`, walidacja Docker Compose). | Automatyzacja CI/CD |

## 2. Gdzie znaleźć konkretną funkcję?

| Szukany element | Lokalizacja w repozytorium |
|---|---|
| Uruchamianie programu i lokalnej bazy PostgreSQL | `start.py`, `Uruchom.bat`, `portable.py` |
| Sieć LAN (HTTPS/CA), kod parowania, QR i tunel Cloudflare | `networking.py`, `desktop/qr.py`, `desktop/launcher.py` |
| Definicje tabel bazy danych i migracje | `admissions/models.py`, `admissions/migrations/` (`0001–0013`), `database/schema.sql` |
| Liczenie punktów (WR I stopień, średnia II stopień, kolejność podyplomowe) | `admissions/domain.py`, `admissions/policies.py` |
| Przebieg naboru (zgłoszenia, weryfikacja, publikacja list, korekty, ślubowanie) | `admissions/services.py` |
| Rejestracja, logowanie, sesje, 2FA (TOTP), zmiana hasła i blokady kont | `admissions/auth.py`, `admissions/accounts.py`, `web/auth.py` |
| Walidacja PESEL, profil kandydata, wyniki matury i Geoportal | `admissions/profiles.py`, `admissions/identity.py` |
| Akademiki (`DS1–DS4`), odległość od kampusu i przydział miejsc | `admissions/housing.py`, `web/views_candidate.py`, `web/static/web/js/maps.js` |
| Katalog kierunków, czesne i wykładowcy | `admissions/catalog_data.py`, `admissions/offers.py`, `admissions/tuition.py`, `admissions/academic_staff.py`, `admissions/content.py` |
| Edycja treści przez administratora (CMS, grafiki, harmonogram) | `admissions/editorial.py`, `desktop/cms_dialogs.py`, `desktop/content_admin.py` |
| Widoki kandydata w przeglądarce | `web/views_candidate.py`, `web/templates/web/candidate/` |
| Widoki komisji w przeglądarce (weryfikacja, ranking na żywo, CSV) | `web/views_commission.py`, `web/templates/web/commission/` |
| Widoki publiczne (Odkryj PK, kierunki, progi, wykładowcy, Kraków, logowanie) | `web/views_public.py`, `web/templates/web/` |
| FAQ oraz prywatne rozmowy kandydata z komisją | `admissions/support.py`, `web/views_support.py` |
| Powiadomienia, linki i kolejka poczty SMTP | `admissions/mailing.py`, `web/notification_links.py`, `web/views_sync.py` |
| Wygląd strony WWW, widok mobilny i tryb ciemny | `web/static/web/css/app.css`, `web/static/web/js/theme.js`, `desktop/theme.py` |
| Bezpieczny dostęp do prywatnych plików i zdjęć | `web/views_files.py`, `admissions/api.py` |
| Interfejs REST API (`/api/*`) i routing serwera | `admissions/api.py`, `server/urls.py` |
| Główne okno i zakładki aplikacji desktopowej | `desktop/app.py`, `desktop/pages.py`, `desktop/flows.py` |
| Kopie zapasowe (ZIP z sumami SHA-256) i odtwarzanie | `backups.py` |
| Apache Kafka i 4 mikroserwisy | `admissions/kafka_events.py`, `microservices/api-gateway/`, `microservices/client-service/`, `microservices/admissions-service/`, `microservices/notification-audit-service/` |
| Zapytania SQL, benchmarki i model 6NF | `database/queries.sql`, `database/benchmark*.py`, `database/benchmark_date.sql`, `database/model_export.py`, `database/models/` |
| Testy automatyczne (`84` Django + `8` mikroserwisów) | `admissions/tests.py`, `admissions/test_*.py`, `web/tests.py`, `tools/test_microservices.py`, `tools/e2e_smoke.py` |

## 3. Spis plików źródłowych według katalogów

### Katalog główny
- `start.py`: główny punkt uruchomienia aplikacji desktopowej, serwera WWW, testów i benchmarków.
- `portable.py`: konfiguracja i uruchamianie przenośnego PostgreSQL 17 oraz ról bazodanowych (`pk_owner`/`pk_app`).
- `networking.py`: obsługa sieci LAN (HTTPS z własnym CA, wykrywanie UDP, parowanie kodem) oraz tunelu Cloudflare.
- `backups.py`: tworzenie i odtwarzanie kopii zapasowych (baza danych, dokumenty i zdjęcia) weryfikowanych sumami kontrolnymi SHA-256.
- `build_portable.py`: budowanie przenośnego pakietu Windows (`RekrutacjaPK.exe`) w PyInstaller.
- `manage.py`: standardowy punkt wejścia poleceń administracyjnych Django.

### `admissions/`
- `models.py`: definicje tabel bazy danych (konta, kierunki, oferty, tury, zgłoszenia, dokumenty, akademiki, wiadomości, audyt).
- `domain.py`: strategie obliczania wyniku rekrutacyjnego (I stopień `WR`, II stopień średnia, podyplomowe kolejność złożenia).
- `policies.py`: tabela premii punktowych `D` oraz reguły kwalifikacyjne.
- `services.py`: transakcyjne operacje procesu rekrutacji (składanie, weryfikacja, operacje zbiorcze, publikacja list, korekty, ślubowanie, sterowanie zegarem).
- `api.py`: punkty końcowe REST API (`/api/*`), autoryzacja dostępu i walidacja przesyłanych plików.
- `auth.py`: sesje tokenowe, logowanie, 2FA (TOTP) i kody odzyskiwania.
- `accounts.py`: zmiana hasła z unieważnianiem innych sesji, blokady kont i administracyjne wycofywanie zgłoszeń.
- `profiles.py`: zapis profilu kandydata, wyników egzaminów, adresu zamieszkania i geokodowanie przez Geoportal (GUGiK).
- `identity.py`: walidacja numeru PESEL (format, data urodzenia, cyfra kontrolna).
- `offers.py`: zestawienia ofert, statusów tur, progów oraz propozycji pokrewnych kierunków.
- `housing.py`: obsługa wniosków o akademiki (`DS1–DS4`) i algorytm przydziału miejsc.
- `support.py`: prywatne wątki wiadomości między kandydatem a komisją.
- `editorial.py`: zapis i walidacja treści oraz grafik redakcyjnych (CMS).
- `kafka_events.py`: publikacja zdarzeń domenowych do Apache Kafka po zatwierdzeniu transakcji (z odcinaniem pól PII).
- `mailing.py`: kolejka i wątek wysyłki powiadomień e-mail przez SMTP.
- `catalog_data.py`, `content.py`, `academic_staff.py`, `campus.py`, `tuition.py`, `demo.py`: dane katalogu, treści informacyjne, sylwetki wykładowców, dane kampusów, czesne i generator danych demo.
- `management/commands/seed_demo.py`, `ensure_app_role.py`: polecenia inicjalizacji zestawu demo oraz ograniczonej roli `pk_app`.
- `migrations/0001..0013`: kolejne migracje schematu bazy danych (w tym wyzwalacze SQL w `0002`, `0005`, `0007` i rozkład kontaktowy 6NF w `0011`).

### `web/`
- `urls.py`: tabela adresów URL portalu przeglądarkowego.
- `auth.py`: obsługa ciasteczek sesji `pk_session`, ograniczenie prób logowania i blokada roli `admin` w portalu WWW.
- `views_public.py`: podstrony publiczne oraz ustawienia konta (katalog, progi, wykładowcy, Kraków, rejestracja, logowanie, 2FA, motyw).
- `views_candidate.py`: podstrony kandydata (pulpit, profil, dokumenty, zgłoszenia, akademiki, ślubowanie, legitymacja, powiadomienia).
- `views_commission.py`: podstrony komisji (kolejka weryfikacji, operacje zbiorcze, ranking na żywo, publikacja list, eksport CSV, statystyki akademików).
- `views_support.py`: obsługa strony FAQ i wątków wiadomości z komisją.
- `views_files.py`: kontrolowany podgląd i pobieranie prywatnych dokumentów oraz zdjęć.
- `views_sync.py`: odświeżanie stanu naboru i licznika powiadomień w tle (HTMX).
- `helpers.py`, `notification_links.py`, `context_processors.py`, `templatetags/pk_icons.py`: funkcje pomocnicze, linki powiadomień, kontekst szablonów i ikony SVG.
- `static/web/css/app.css`, `static/web/js/theme.js`, `static/web/js/maps.js`: arkusz stylów (w tym motyw ciemny i RWD), przełącznik motywu oraz mapy na `<canvas>`.
- `templates/web/`: 49 szablonów HTML portalu.

### `desktop/`
- `app.py`: główne okno aplikacji desktopowej, logowanie administratora, nawigacja i synchronizacja w tle.
- `launcher.py`: ekran wyboru trybu pracy (lokalny, serwer dla zespołu, połączenie z serwerem).
- `pages.py`: zakładki panelu administratora (`Portal i sieć`, `Nabór i symulacja`, `Konta i pomoc`, `Treści i katalog`, `Kopie i audyt`) oraz widoki robocze.
- `cms_dialogs.py`, `content_admin.py`: okna edycji kierunków, czesnego, wykładowców, akademików, harmonogramu i treści portalu.
- `flows.py`, `offer_form.py`, `client.py`: okna dialogowe akcji, formularz oferty oraz klient HTTP/HTTPS.
- `theme.py`, `widgets.py`, `visuals.py`, `page_transition.py`, `programme_marks.py`, `media.py`, `photos.py`, `qr.py`: motywy kolorystyczne, komponenty UI, animacje, obsługa grafik i kody QR.
- `discover.py`, `krakow.py`, `lecturers.py`, `campus_map.py`, `overview_map.py`: podgląd i edycja treści informacyjnych oraz map w aplikacji desktopowej.
- `dashboard.py`, `profile_forms.py`, `housing_ui.py`, `onboarding.py`: moduły widoków z wersji 1.0 utrzymywane dla zgodności testów GUI (`tools/ui_smoke.py`).

### `server/` i `microservices/`
- `server/settings.py`, `urls.py`, `middleware.py`, `wsgi.py`: ustawienia Django, kompresja WhiteNoise, nagłówki bezpieczeństwa HTTP i obsługa proxy.
- `microservices/api-gateway/` (`app.py`, `wsgi.py`): brama wejściowa (routing Strangler Fig, limit 300 żądań/min, autoryzacja `/events/*`, metryki P95).
- `microservices/client-service/` (`app.py`, `wsgi.py`): niezależny mikroserwis kliencki bez dostępu do bazy danych.
- `microservices/admissions-service/` (`Dockerfile`, `entrypoint.sh`): skonteneryzowany rdzeń domenowy (migracje jako `pk_owner`, uruchomienie Gunicorn jako `pk_app`).
- `microservices/notification-audit-service/` (`app.py`, `consumer.py`, `storage.py`, `schema.sql`): konsument Apache Kafka zapisujący zdarzenia do osobnej bazy audytowej z deduplikacją i kolejką DLQ.

### `database/` i `tools/`
- `database/queries.sql`, `normalization_examples.sql`, `benchmark_date.sql`: zapytania referencyjne SQL, przykłady normalizacji i eksperyment indeksowania daty.
- `database/model_export.py`, `benchmark.py`, `query_rewrite.py`, `denormalization.py`, `normalization_cases.py`, `index_capabilities.py`: generator modelu 6NF oraz skrypty pomiarowe PostgreSQL.
- `tools/test_microservices.py`, `test_networking_unit.py`, `e2e_smoke.py`, `ui_smoke.py`, `ui_document_checks.py`, `launch_smoke.py`: testy integracyjne, sieciowe, E2E i interfejsu.
- `tools/provision_tenant.py`: generator izolowanej konfiguracji Docker Compose dla osobnej uczelni.
- `tools/package_source.py`: pakowanie czystych źródeł projektu do archiwum ZIP lub katalogu repozytorium.
