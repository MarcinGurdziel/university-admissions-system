# Cykl życia oprogramowania (SDLC), strategia testowania i CI/CD

Dokument opisuje pełny cykl życia projektu **Rekrutacja PK** (od prototypowania po zarządzanie wersjami i automatyczne potoki CI/CD), uzasadnienie wybranej strategii testowania oraz udokumentowany wpływ testów na poprawki kodu.

---

## 1. Pełny cykl życia oprogramowania (6 etapów)

### Etap 1 — Prototypowanie i weryfikacja użyteczności
- Przed finalizacją interfejsów powstały iteracyjne prototypy ekranów katalogu kierunków, harmonogramu tur, kart wyników `WR`, mapy akademików oraz eksploratora wykładowców.
- **Wnioski z prototypów i testów eksploracyjnych bezpośrednio zmieniły zakres produktu:**
  - Po testach eksploracyjnych prototypu `v0.2` rozszerzono wymaganie `F03` o publiczny portal informacyjny przed logowaniem („Odkryj PK”, „Życie na PK”, „Poznaj Kraków”) — kandydaci potrzebowali poznać ofertę przed założeniem konta ([WYMAGANIA.md](../WYMAGANIA.md)).
  - Przegląd ergonomii i interfejsu wersji desktopowej oraz webowej doprowadził do przeniesienia rzadko używanych opcji (wybór edycji, ustawienia 2FA, bezpieczeństwo) z pierwszego planu do menu kontekstowego, kompaktowego układu nagłówków (bez wypychania treści w dół) oraz zastąpienia surowych formularzy CMS wizualną edycją kontekstową bezpośrednio na stronach.
  - Zrezygnowano z ręcznego przesyłania plików `.json` przez kandydatów na rzecz portalu przeglądarkowego i parowania kodem/QR dla administratorów.

### Etap 2 — Projektowanie architektury
- Zastosowano formalny rejestr decyzji architektonicznych (**ADR-01..ADR-07** w [DECYZJE-ARCHITEKTURY.md](DECYZJE-ARCHITEKTURY.md)), modelowanie 3-warstwowe ArchiMate ([uczelnia-warstwy.puml](models/uczelnia-warstwy.puml)), pełną normalizację bazy danych do **6NF** z dowodem bezstratności ([NORMALIZACJA.md](../database/NORMALIZACJA.md)) oraz ewolucję do 4 niezależnych mikroserwisów połączonych przez **Apache Kafka** ([ARCHITEKTURA-MIKROSERWISY.md](ARCHITEKTURA-MIKROSERWISY.md)).

### Etap 3 — Implementacja
- Kod rozdzielono na niezależne jednostki z jawnymi granicami odpowiedzialności:
  - Jądro reguł obliczeniowych (`admissions/domain.py`) bez zależności od Django ORM ani GUI (wzorzec Strategii).
  - Transakcyjne przypadki użycia (`admissions/services.py`, `offers.py`, `housing.py`, `profiles.py`) z ustaloną kolejnością blokad (`Campaign → Offer → Application`) zapobiegającą zakleszczeniom.
  - 4 niezależne mikroserwisy kontenerowe (`microservices/api-gateway`, `client-service`, `admissions-service`, `notification-audit-service`) oraz natywny klient administratora (`desktop/`).

### Etap 4 — Testowanie i weryfikacja jakości
- Zastosowano wielowarstwową **piramidę testów** uruchamianą zarówno lokalnie, jak i automatycznie w CI (szczegóły w punkcie 2).

### Etap 5 — Wdrożenie
- System obsługuje 2 spójne tryby wdrożenia:
  1. **Pakiet przenośny Windows + tunel HTTPS na żądanie (`build_portable.py` + `Uruchom.bat`):** główny tryb pracy bez stałego hostingu 24/7 — serwer i baza PostgreSQL 17 startują na komputerze operatora, a po uruchomieniu administrator może udostępnić Portal Webowy przez sieć LAN albo publiczny tunel HTTPS (Cloudflare Quick Tunnel / Tailscale Funnel) włączany z zakładki **Administracja**.
  2. **Konteneryzacja mikroserwisowa (`docker-compose.yml` + `docker-compose.tenant.yml`):** pełny klaster 4 niezależnych mikroserwisów + Apache Kafka 3.9 KRaft + 2 izolowane bazy PostgreSQL 17 (z rozdziałem ról `pk_owner`/`pk_app`), gotowy do wdrożenia uczelnianego lub dedykowanego per klient.

### Etap 6 — Zarządzanie kolejnymi wersjami
- **Wersjonowanie semantyczne (SemVer `MAJOR.MINOR.PATCH`):** każdy mikroserwis utrzymuje własny plik `VERSION` (`pk-api-gateway: 1.0.0`, `pk-web-client: 1.0.0`, `pk-admissions-core: 1.1.0`, `pk-notification-audit: 1.0.0`) i wystawia go w `/health`, co umożliwia niezależne wydania i wykrywanie niezgodności kontraktów.
- **Wersjonowanie ewolucji danych i reguł:**
  - Schemat bazy danych obejmuje migracje Django `0001`–`0013`. Migracja `0011` rozkłada kontakt na kotwicę i fakty oraz zachowuje zgodny zapis przez widok. Eksport modelu wykonuje oddzielną kontrolę bezstratności. Migracje `0012` i `0013` dodają cele powiadomień, rozmowy z komisją i preferencję motywu.
  - Reguły rekrutacji: jawne pole `Offer.rule_version` (`2027.1` → `2027.2`) chroniące historyczne publikacje przed wstecznym przeliczeniem.
  - Kontrakty zdarzeń Kafki: jawne pole `schema_version: "1.0"` w każdej kopercie JSON.
- **Strategia Git i rollback:** praca na krótkich gałęziach funkcjonalnych (GitHub Flow), weryfikacja przez obowiązkowe joby CI przed scaleniem do `main`, a przed każdą aktualizacją produkcyjną tworzenie spójnej kopii ZIP z manifestem SHA-256 (`backups.py`) pozwalającej na odtworzenie instancji do nowej bazy w ≤ 30 min (`N09`).

---

## 2. Uzasadnienie wybranego podejścia do testowania

W projekcie świadomie **zrezygnowano z mockowania bazy danych (np. podmiany PostgreSQL na SQLite w testach jądra)** na rzecz testów integracyjnych na prawdziwym silniku PostgreSQL 17. Uzasadnienie:
- Kluczowe reguły integralności (`pk_application_guard`, niezmienność publikacji `pk_immutable_publication`, widok zapisywalny 6NF `admissions_candidatecontact`, blokady `SELECT ... FOR UPDATE SKIP LOCKED`, indeksy `GIN`/`BRIN`) działają wyłącznie w PostgreSQL — mock lub SQLite ukryłyby błędy SQL i wyścigi współbieżności.
- Z kolei lekkie mikroserwisy (`pk-api-gateway`, `pk-web-client`, `pk-notification-audit`) są testowane **na żywych lokalnych gniazdach HTTP** (`tools/test_microservices.py`) z odizolowaną bazą konsumenta i weryfikacją pełnego przepływu zdarzeń (`Core → Kafka envelope → Consumer → Gateway → WebClient`).

| Warstwa testów | Narzędzie / Plik | Zakres weryfikacji |
|---|---|---|
| Jednostkowe reguł domenowych | `admissions/tests.py` | Strategie `WR` (I/II/PG), wartości brzegowe `Decimal`, premie `D`, remisy. |
| Integralność SQL, 6NF i współbieżność | `admissions/test_contact_facts.py`, `test_revision.py`, `test_housing.py`, `test_mailing.py`, `test_evidence_and_staff.py` | Bezstratność 6NF, uprawnienia roli `pk_app`, równoległe szkice i publikacje (brak duplikatów), przydział akademików, ponowienia SMTP. |
| Bezpieczeństwo i Portal Webowy | `web/tests.py` | Izolacja ról (blokada `admin` na Web, blokada awansu kandydata), CSRF, Open Redirect, nagłówki CSP/HSTS/no-store, uploady Pillow i blokada SVG, CMS i ceny studiów płatnych. |
| Mikroserwisy i Apache Kafka | `tools/test_microservices.py` | Routing API Gateway, `X-Request-ID`, brzegowy rate-limit `429`, brak dostępu do DB w `pk-web-client`, commit-safe publikacja zdarzeń, idempotencja konsumenta, DLQ i metryki P95. |
| Sieć i TLS/CA | `tools/test_networking_unit.py` | Prywatne CA, parowanie kodem, walidacja publicznych adresów HTTPS i tunelu. |
| Akceptacyjne E2E + Wydajność + GUI | `tools/e2e_smoke.py --https --capture-ui`, `tools/ui_smoke.py` | 12 równoczesnych klientów HTTPS, pomiar P95 `N07`, kopia/odtworzenie ZIP z SHA-256, renderowanie widoków Qt. |
| Eksperymenty wydajnościowe SQL | `database/benchmark.py`, `query_rewrite.py`, `denormalization.py` | Plany `EXPLAIN (ANALYZE, BUFFERS)` przed/po na 100 tys. rekordów. |

---

## 3. Wpływ wyników testów na poprawę kodu (rejestr dowodowy)

| Wykryty problem (źródło testu) | Wpływ na kod i wprowadzona poprawka | Test regresyjny zabezpieczający poprawkę |
|---|---|---|
| **Kolizja portów przy starcie lokalnym (v0.5.1)** — wykryta przez `tools/launch_smoke.py` przy zajętym porcie 58421. | Dynamiczny przydział wolnego portu i przekazanie go do okna logowania przez plik portu (`portable.report_bound_port`). | `tools/launch_smoke.py` |
| **Niezgodność kodu pocztowego w Geoportalu (v0.6.1)** — wykryta podczas testów modułu akademików. | Wprowadzenie wyjątku `PostalCodeMismatch`, zapis adresu razem ze współrzędnymi oraz sugestia kodu pocztowego w UI przed zapisem. | `admissions/test_housing.py` |
| **Luki bezpieczeństwa portalu webowego (przegląd bezpieczeństwa v1.1):** wylogowanie metodą `GET`, brak walidacji `next` (Open Redirect), obecność `demo_password` w kodzie HTML, brak nagłówków `CSP`/`Cache-Control: no-store`. | Wymuszenie `POST + CSRF` dla `/wyloguj` i `/edycja`, funkcja `safe_redirect_target()`, serwerowe logowanie kont demo bez wycieku hasła, `SecurityHeadersMiddleware` w `server/middleware.py`. | `web/tests.py::test_security_headers_open_redirect_demo_password_and_post_logout` |
| **Ryzyko eskalacji uprawnień kandydata do pracownika** — wykryte w przeglądzie ról. | Twarda blokada w `admissions/api.py` zmiany roli konta kandydata + dedykowana akcja `create_staff` z audytem. | `web/tests.py::test_candidate_cannot_be_promoted_to_staff_and_admin_can_create_staff` |
| **Niespójności wizualne Qt i Web (testy zrzutów ekranu):** przycięte cyfry w `QSpinBox` stylu Fusion, brakujący glif strzałek `↗`/`✓` w `Segoe UI`, kadrowanie zdjęć „Poznaj Kraków” w portalu webowym. | Zastąpienie `QSpinBox` przez `QLineEdit + QIntValidator`, użycie wektorowej ikony `line_icon('external')`, klasa CSS `.place-thumb img` z `object-fit: cover`. | Zautomatyzowane skrypty zrzutów Qt + `tools/ui_smoke.py` |
| **Zamykanie połączenia DB w teście `FileResponse` na Windowsie** — wykryte przez `start.py --test` przy nowym teście uploadów mediów. | Zamknięcie strumienia `file_to_stream` bez przedwczesnego emitowania sygnału `request_finished` wewnątrz transakcji `TestCase`. | `web/tests.py::test_editorial_media_upload_security_and_visual_cms` |
| **Brak obsługi reverse-proxy / API Gateway** — wykryte przy konfiguracji pracy za bramą. | Dodanie flagi `PK_TRUST_PROXY=1` w `server/middleware.py` z zachowaniem domyślnej blokady spoofingowej dla pracy lokalnej. | `tools/test_microservices.py` + `web/tests.py` |
| **Współdzielenie ciasteczek w `requests.Session` w reverse-proxy `pk-api-gateway`** — wykryte przez `tools/test_microservices.py::test_03` (brak świeżego tokena `pk_client_csrf` dla kolejnej sesji). | Wyłączenie buforowania ciasteczek w sesjach HTTP proxy (`DefaultCookiePolicy(allowed_domains=[])`) i bezpieczne przekazywanie wielokrotnych nagłówków `Set-Cookie`. | `tools/test_microservices.py::test_03_web_client_pages_auth_and_zero_db_flow_through_gateway` |
| **Otwarty kanał `/events/*`, niepoprawny format `CLUSTER_ID` Kafka KRaft oraz brakujące ścieżki *Strangler Fig* (weryfikacja konfiguracji v2.0).** | Blokada `/events/ingest` na bramie API Gateway (`403`), tryb *fail-closed* `X-Internal-Token` z `hmac.compare_digest`, izolacja `actor_id` dla kandydatów na `/events/recent` i blokada `/events/dlq` dla nie-personelu; 22-znakowe Base64 UUID dla Kafka KRaft; routing *Strangler Fig* ze wspólną sesją `pk_session` oraz rozdział ról DB `pk_owner`/`pk_app` w kontenerach (`ensure_app_role`). | `tools/test_microservices.py::test_04_kafka_consumer_idempotency_dlq_and_zero_trust_auth` + `test_07_strangler_fig_routing_and_packaging_integrity` |

---

## 4. Potok CI/CD (GitHub Actions)

Konfiguracja znajduje się w [.github/workflows/ci.yml](../.github/workflows/ci.yml) i uruchamia automatycznie 4 etapy przy każdym `push` i `pull_request`:
1. **`core-tests`** — uruchamia `postgres:17-alpine`, tworzy rolę `pk_app`, sprawdza składnię i wykonuje 84 testy Django oraz portalu (weryfikowane m.in. w rewizji odbiorowej `9bde3fa` i kolejnych poprawkach).
2. **`microservices-tests`** — wykonuje osiem testów kontraktowych `tools/test_microservices.py`. Obejmują routing Gateway, izolację klienta, kopertę zdarzeń, idempotencję i DLQ. Rzeczywisty broker uruchamia osobne zadanie.
3. **`security-audit`** — uruchamia statyczną analizę bezpieczeństwa **`bandit`** (fail przy podatnościach `HIGH`) oraz audyt zależności **`pip-audit`** (weryfikacja mierzalnego kryterium `N03`).
4. **`docker-build`** — waliduje oba manifesty Compose, uruchamia w każdym broker Kafka i po osiągnięciu gotowości sprawdza odczyt tematów. Następnie buduje cztery obrazy usług. Kontrola uruchomienia wykrywa błędy konfiguracji KRaft, które pozostają niewidoczne dla statycznego sprawdzenia manifestu i samej budowy obrazu.
