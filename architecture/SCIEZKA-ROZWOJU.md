# Ścieżka rozwoju aplikacji — Rekrutacja PK

Dokument przedstawia skróconą, chronologiczną historię ewolucji systemu **Rekrutacja PK** — od wersji bazowej (`v1.0`) opartej wyłącznie na aplikacji desktopowej po architekturę hybrydową (aplikacja desktopowa + portal webowy + 4 mikroserwisy z Apache Kafka) gotową do wdrożenia i prezentacji. Materiał jest przygotowany w formie gotowej do włączenia do sprawozdania projektowego.

---

## 1. Punkt wyjścia (wersja bazowa)

Wersja wyjściowa systemu była kompletną aplikacją desktopową (`PySide6` + `Django REST Framework` + przenośny `PostgreSQL 17` w modelu 6NF), w której **wszystkie role** (gość, kandydat, komisja rekrutacyjna, administrator) musiały pobierać i uruchamiać program na własnym komputerze. Praca wielostanowiskowa wymagała ręcznego przekazywania plików konfiguracyjnych `.json`, a projekt nie zawierał jeszcze warstwy webowej, dekompozycji mikroserwisowej ani potoków CI/CD.

---

## 2. Etapy ewolucji systemu

| Etap | Zakres zmian | Główny cel i efekt |
|---|---|---|
| **1. Podział ról i Portal Webowy** | Wprowadzenie przeglądarkowego portalu webowego (`web/`, HTMX + Alpine.js, działanie również offline) dla kandydatów, gości i komisji; pozostawienie aplikacji desktopowej wyłącznie dla administratorów (wielostanowiskowo). | Kandydaci i komisja nie muszą instalować programu; pełna zgodność z [WYMAGANIA.md](../WYMAGANIA.md) oraz brak zmian w schemacie bazy 6NF (migracje `0001–0011`, ponowne użycie tabeli sesji). |
| **2. Uproszczenie sieci (bez plików `.json`)** | Usunięcie ręcznej wymiany plików `.json`; dodanie parowania kodem/QR w sieci LAN oraz udostępniania portalu przez zaufany tunel HTTPS (Cloudflare Quick Tunnel / Tailscale Funnel) włączany z panelu administratora. | Proste uruchamianie na jednym laptopie bez płatnego hostingu 24/7 i bez konieczności ręcznej konfiguracji certyfikatów po stronie kandydatów. |
| **3. Audyt UX/UI, spójność i ergonomia** | Ujednolicenie widoków między wersją webową i desktopową (harmonogram tur, karty wykładowców, kafelki kierunków, kadrowanie zdjęć „Poznaj Kraków”, akademiki), kompaktowe nagłówki, usunięcie zdublowanych kontrolek i przeniesienie rzadkich opcji (wybór edycji, 2FA) z pierwszego planu. | Wyższa czytelność interfejsu na różnych rozdzielczościach i szybsza, spójna obsługa codziennych scenariuszy. |
| **4. Bezpieczeństwo (Cybersec) i wizualny CMS** | Twarda izolacja ról (blokada zmiany kandydata w pracownika + osobna akcja tworzenia konta pracownika z audytem), `POST + CSRF` dla wylogowania i zmiany edycji, ochrona przed Open Redirect, nagłówki `CSP`/`no-store`, walidacja grafik (Pillow, blokada SVG). Dodanie wizualnej edycji treści portalu (kierunki, wykładowcy, harmonogram, akademiki, czesne, grafiki). | Zgodność z dobrymi praktykami bezpieczeństwa webowego oraz możliwość aktualizacji treści i oferty rekrutacyjnej bez ingerencji w kod źródłowy. |
| **5. Mikroserwisy, Apache Kafka i CI/CD** | Dekompozycja systemu na 4 niezależne kontenerowe mikroserwisy (`pk-api-gateway`, `pk-web-client`, `pk-admissions-core`, `pk-notification-audit`), wdrożenie szyny zdarzeń **Apache Kafka 3.9 (KRaft)** (publikacja *commit-safe*, idempotencja, DLQ, uwierzytelnianie Zero-Trust), szablon wdrożenia *multi-tenant* pod klienta oraz potok CI/CD w GitHub Actions. | Niezależne budowanie, wersjonowanie i wdrażanie komponentów, formalna dokumentacja (diagramy ERD/klas/ArchiMate, mierzalne metryki NFR, analiza biznesowa i ryzyk). |
| **6. Optymalizacja wydajności i refaktoryzacja** | Usunięcie zbędnych pełnych skanów bazy w widokach webowych i zapytań kontekstu przy żądaniach HTMX, pula połączeń Keep-Alive i równoległe ładowanie danych w aplikacji desktopowej, jednoprocesowy start serwera ze zrzuceniem uprawnień bazy (`pk_owner` → `pk_app`), usunięcie ok. 350 linii zduplikowanego i martwego kodu. | Znaczące skrócenie czasu odpowiedzi portalu i przełączania zakładek w aplikacji desktopowej, prostszy i łatwiejszy w utrzymaniu kod. |
| **7. Stabilizacja tunelu HTTPS i sieci LAN** | Weryfikacja propagacji DNS tunelu Cloudflare przez DoH przed ujawnieniem linku (eliminacja zatruwania negatywnego cache DNS w Windows), flaga `--no-chunked-encoding`, poprawki Cheroot SSL (`OP_IGNORE_UNEXPECTED_EOF`), priorytetyzacja realnego interfejsu Wi-Fi/LAN nad wirtualnymi bramkami Hyper-V/WSL (`172.x.x.1`), `CONN_HEALTH_CHECKS` i logowanie błędów WSGI. | Natychmiastowe otwieranie portalu od pierwszego żądania po włączeniu tunelu, niezawodne formularze `POST`/CSRF oraz poprawny adres LAN w panelu serwera. |

---

## 3. Weryfikacja końcowa i stan obecny

Wszystkie etapy rozwoju zostały zabezpieczone testami automatycznymi i zweryfikowane po finalnych zmianach:
- **Testy jądra, bazy PostgreSQL 6NF, bezpieczeństwa i portalu webowego (`start.py --test`):** 72/72 zaliczone bez błędów.
- **Testy integracyjne mikroserwisów i Apache Kafka (`tools/test_microservices.py`):** 7/7 zaliczone (m.in. routing API Gateway, rate-limiting `429`, idempotencja konsumenta, DLQ, Zero-Trust, izolacja klienta webowego od bazy).
- **Testy sieciowe i wydajnościowe (`tools/test_networking_unit.py`, `tools/e2e_smoke.py --https`):** zweryfikowany próg wydajnościowy `P95 ≈ 111 ms` (poniżej wymaganego progu `N07`), poprawny ranking adresów LAN oraz testy na żywo przez prawdziwy tunel Cloudflare (pierwsze żądanie `200 OK`, poprawne logowanie z CSRF dla kandydata i komisji, 0 błędów `SSLEOFError` w logach serwera).

---

## 4. Planowane kierunki dalszego rozwoju

Architektura projektu umożliwia płynne rozszerzanie systemu w kolejnych iteracjach bez przebudowy jądra:
1. **Stała domena uczelniana / nazwany tunel lub klaster produkcyjny:** przejście z tymczasowego tunelu *Quick Tunnel* na stały adres HTTPS (np. Cloudflare Named Tunnel lub wdrożenie kontenerowe na infrastrukturze uczelni).
2. **Integracja z usługami uczelnianymi:** podłączenie zewnętrznego dostawcy tożsamości (SSO/CAS) oraz wymiana zdarzeń przez Kafkę z systemami dziekanatowymi (np. USOS) i bramką płatności online.
3. **Dedykowane wdrożenia pod klienta (*multi-tenant*):** uruchamianie izolowanych zestawów kontenerów dla kolejnych wydziałów lub uczelni na bazie przygotowanego szablonu `docker-compose.tenant.yml`.
