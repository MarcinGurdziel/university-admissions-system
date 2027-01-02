# Baza wymagań — Rekrutacja PK 1.0

Identyfikatory wiążą specyfikację z implementacją i testami. MUST oznacza warunek odbioru końcowego, SHOULD ważny element jakościowy. Zmiany kryteriów mają datę, uzasadnienie i przypisany sposób weryfikacji.

## 20 wymagań funkcjonalnych

| ID | MoSCoW | Wymaganie i sprawdzalny warunek odbioru | Implementacja |
|---|---|---|---|
| F01 | MUST | Rejestracja, logowanie, wylogowanie i odzyskanie dostępu jednorazowym kodem. TOTP można włączyć oraz wyłączyć hasłem i aktualnym kodem; odzyskanie unieważnia stare sesje, wyłączenie TOTP pozostałe sesje. | api.py, auth.py |
| F02 | MUST | Role Kandydat, Komisja i Administrator; kandydat nie odczyta ani nie zmieni cudzych dokumentów/zgłoszeń przez API. Administrator zmienia rolę innego konta. | `services.require_staff`, autoryzacja API |
| F03 | MUST | Jedna karta na kierunek i stopień, z wyborem trybu. Filtry obejmują nazwę, stopień, tryb i wydział. Kandydat widzi opis, sylabus, zasady, terminy i semestralną kwotę przykładową dla płatnych trybów. Komisja ma stan publikacji, limit, minimum i potwierdzone miejsca. | `api.catalog`, `desktop/discover.py` |
| F04 | MUST | Oferty mają parametry naboru i harmonogram 3/2/2 tur o wspólnym końcu. Przed pierwszą turą danego stopnia komisja i administrator tworzą ofertę i zmieniają warunki naboru do czasu pierwszego zgłoszenia. Nową edycję i scenariusze demo uruchamia administrator. | `offers.py`, `Campaign`, `Round`, `Offer`, `restart_campaign` |
| F05 | MUST | Rejestracja i profil wymagają unikatowego PESEL z poprawną datą i cyfrą kontrolną, telefonu i adresu zamieszkania. Profil zapisuje także wyniki matury lub kwalifikacji, tytuł i średnią. PESEL trafia do prywatnej tabeli tożsamości, a zgłoszenie utrwala dane potrzebne do wyjaśnienia wyniku. | `profiles.py`, `CandidateIdentity`, `Residence`, `input_snapshot` |
| F06 | MUST | Kandydat zapisuje szkic i składa jedno zgłoszenie na ofertę; ponowienie żądania nie duplikuje rekordu ani chwili złożenia. | `create_application`, `submit` |
| F07 | MUST | Zdjęcie i dokumenty wielokrotnego użytku mają wersje w profilu. Zgłoszenie utrwala wersję odpowiednich załączników przy złożeniu. Potwierdzenie wpłaty jest przypisane do zgłoszenia. Akceptacja zdjęcia działa dla sprawdzonej wersji, którą ślubowanie zapisuje w historii. | `ProfilePhoto`, `ProfileDocument`, `Document`, `review`, `take_oath` |
| F08 | MUST | Zatwierdzenie opłaty wymaga dowodu i zgodnej kwoty. Zaznaczenie zgodności wyłącza pole innej kwoty w GUI, a API odrzuca sprzeczne dane. Inną kwotę zapisuje się przy zwrocie lub odrzuceniu. | `submit`, `review`, trigger kwoty |
| F09 | MUST | Komisja akceptuje, odrzuca lub zwraca zgłoszenie z uzasadnieniem. Zbiorcza akceptacja pokazuje gotowe pozycje i powody pominięcia. Portfolio obowiązkowe sprawdzane jest według konkretnej oferty, premie według zgłoszenia. Zachowane są filtry. | `review`, `batch_operation`, `desktop/flows.py` |
| F10 | MUST | I stopień: WR do 1000, D=0/10/20/30/40/50 według katalogu osiągnięć projektu, wyróżnienie portfolio podnosi P2. II stopień: wyłącznie średnia. Podyplomowe: kolejność kompletnych zgłoszeń i dyplom co najmniej I stopnia. | domain.py, policies.py, testy granic |
| F11 | MUST | Komisja filtruje oferty według nazwy, wydziału, stopnia i trybu oraz otwiera ranking roboczy aktualizowany co 5 s. Publikacja następuje po zamknięciu i rozpatrzeniu zgłoszeń. Współbieżna publikacja tworzy jedną wersję, a remisy przyjmujemy w całości. | `ranking_preview`, `publish`, `batch_operation`, `page_ranking` |
| F12 | MUST | Kandydat widzi etapy i najbliższą czynność. Karta wyniku pokazuje składniki, wzór i wersję. Pulpit pracowników pokazuje liczbę osób, zgłoszeń, spraw oczekujących, potwierdzeń i zainteresowanie kierunkami według tur. | `api.workspace`, pulpit, harmonogram, `ScoreCard` |
| F13 | MUST | Rezerwowy/nieprzyjęty może ponownie złożyć zgłoszenie w następnej turze; już potwierdzone miejsca zmniejszają dostępną pulę. | `candidate_decision('continue')`, `publish` |
| F14 | MUST | Kandydat potwierdza miejsce lub wycofuje zgłoszenie. Brak potwierdzenia wygasa przy końcu tury. Po wszystkich turach osoba z potwierdzonym miejscem na uruchomionym kierunku, PESEL i zaakceptowanym zdjęciem może złożyć ślubowanie. Scenariusz zgłasza stan na podstawie wyniku tych samych warunków. | `candidate_decision`, `move_clock`, `take_oath`, `demo.run_scenario` |
| F15 | MUST | Minima domyślnie wynoszą 20/10/10. Po osiągnięciu minimum kandydat z potwierdzonym miejscem widzi informację o planowanym starcie, a od drugiej tury I/II stopnia widzi ryzyko przy zbyt małym zainteresowaniu. Rozstrzygnięcie następuje na koniec naboru. | `offer_data`, `move_clock`, `finalize` |
| F16 | MUST | Przy ryzyku kandydat otrzymuje informację i może dodać alternatywne zgłoszenie w otwartej turze, zachowując dotychczasowe. | karta zgłoszenia, katalog, powiadomienie |
| F17 | MUST | Powiadomienia obejmują złożenie, weryfikację, publikację, wygaśnięcie, zagrożenie i koniec naboru; użytkownik oznacza własne wiadomości jako przeczytane. | `Notification`, `notify` |
| F18 | MUST | Audyt zapisuje operacje; korekta opublikowanego wyniku wymaga przyczyny i nowej wersji, a poprzedni wynik pozostaje odczytywalny. | `AuditEvent`, triggery, `publish`, `history` |
| F19 | SHOULD | Komisja eksportuje potwierdzone przyjęcia do CSV; eksport ma ograniczony zestaw danych i zabezpiecza komórki przed wykonaniem formuły. | `export`, `csv_safe` |
| F20 | MUST | Ogólna zakładka progów dzieli wyniki według stopnia, trybu i tury; pokazuje „-” przed publikacją, próg punktów/średniej albo kolejność PG, a po finalnym anulowaniu „nie uruchomiono”. | `thresholds`, `page_thresholds` |

Wymagania F01–F20 opisują funkcje wersji 1.0. Testy w `admissions/tests.py` i `tools/e2e_smoke.py` sprawdzają reguły, role i przebieg naboru.

## 10 wymagań niefunkcjonalnych

| ID | MoSCoW | Warunek odbioru | Stan w wersji 1.0 |
|---|---|---|---|
| N01 | MUST | Python i obiektowy podział GUI/API/przypadków użycia/reguł/persystencji; strategie I/II/PG mają wspólny interfejs i niezależne testy. | Zaimplementowano |
| N02 | MUST | PostgreSQL egzekwuje klucze, unikalność, zakresy i zgodność relacji; krytyczne publikacje są atomowe i odporne na równoległe żądania. | Testy SQL i współbieżności |
| N03 | MUST | Hasła haszowane, sesje wygasają i są odwoływane, pliki prywatne, uprawnienia w API. PostgreSQL dostępny tylko na serwerze, klienci LAN łączą się przez HTTPS z walidacją certyfikatu. | Implementacja i testy TLS/autoryzacji |
| N04 | MUST | Ta sama wersja danych i reguł odtwarza ten sam wynik z dokładnością Decimal; publikacje nie są nadpisywane. | Testy punktacji, historii i triggerów |
| N05 | MUST | Pakiet Windows x64 działa po rozpakowaniu z dołączonym Pythonem i PostgreSQL. Ekran startowy umożliwia pracę lokalną, uruchomienie serwera i połączenie klienta. Klient wykrywa serwer własnej uczelni, paruje się kodem lub używa zapamiętanego certyfikatu. Tryb klienta korzysta z bazy serwera. | Test uruchomienia, parowania i ponownego połączenia |
| N06 | SHOULD | Interfejs polski, spójna paleta PK/wydziałów, czytelne stany i błędy, obsługa klawiatury; czytelność przy 1280×800 i większej rozdzielczości. | Test widoków Qt i kontrola zrzutów |
| N07 | SHOULD | Świeży zestaw demonstracyjny i 58 ofert; jeden lokalny klient wykonuje 5 żądań rozgrzewki oraz 30 mierzonych GET /api/catalog. P95 nearest-rank ≤2000 ms, z zapisaniem wszystkich czasów, liczby zgłoszeń, protokołu i sprzętu. Pomiar obejmuje żądanie oraz JSON, bez rysowania GUI. | Automatyczny pomiar w tools/e2e_smoke.py; wynik dla każdego wydania |
| N08 | MUST | Żądania API nie blokują GUI. Serwer obsługuje równoległych klientów, jest źródłem czasu naboru i waliduje termin zapisu. Klient sprawdza zmiany co 5 s, zachowuje filtry i sygnalizuje zmiany podczas edycji. Ponowienie utworzenia/publikacji nie duplikuje danych. | Test 12 klientów HTTPS na połączeniu lokalnym |
| N09 | MUST | Kopia obejmuje bazę i dokumenty; odtworzenie do nowej bazy sprawdza sumy i liczebności, cel ≤30 min dla zestawu demonstracyjnego. | Skrypt oraz test kopii/odtworzenia |
| N10 | MUST | Model ma analizę zależności i normalizacji do 6NF, jawne uzasadnienie fizycznych odstępstw, odtwarzalne pomiary przed/po oraz śledzenie wymagań w dokumentacji technicznej. | Model wszystkich tabel, test bezstratności, fizyczny rozkład kontaktu i eksperymenty indeksu, SELECT oraz denormalizacji |

## Granice i ustalenia techniczne

W projekcie rekrutujemy na I stopień, II stopień i studia podyplomowe. Wpłaty, uruchomienie ofert, aktywacja kont i ślubowanie mają przebieg demonstracyjny. Aplikacja korzysta z publicznej usługi lokalizacji adresów Geoportalu na żądanie kandydata. Linki do projektów GitHub służą komisji do oceny portfolio. Dostarczony informator wyznacza nazwy kierunków i zawodów, a reguły WR i minima są ustaleniami zespołu.

Dokumentacja obejmuje proces, wymagania i przypadki użycia, architekturę, model obiektowy i bazodanowy, transakcje, pomiary i odtwarzanie. Wspólne identyfikatory wiążą te opisy z implementacją i testami.

## Jawna zmiana ustaleń w wersji 0.2

Rozszerzono istniejące identyfikatory o tryb klient–serwer, premie stopniowane, zdjęcie, ślubowanie, operacje zbiorcze i archiwum naborów. Wersja reguł 2027.2 zachowuje historyczne publikacje 2027.1. Ślubowanie i legitymacja mają charakter demonstracyjny. Katalog osiągnięć opisuje reguły aplikacji.

## Zmiany w wersji 0.3

Po testach eksploracyjnych rozszerzono F03 o portal informacyjny przed logowaniem. „Odkryj PK” i „Życie na PK” pokazują ofertę oraz oficjalne materiały o uczelni. F05, F07–F09 i F14 uwzględniają profil, współdzieloną decyzję o zdjęciu oraz jednoznaczną kontrolę dowodu wpłaty. Dane semestralne i scenariusze są demonstracyjne. Uzasadnienia decyzji zawierają [notatki techniczne](architecture/NOTATKI-TECHNICZNE.md).

## Zmiany w wersji 0.4

Pulpit kandydata pokazuje terminy, informacje o akademikach i materiały studenckie. Po osiągnięciu minimum potwierdzeń udostępnia plan zajęć lub stronę dla studentów, aktywację konta, Deltę i zaproszenie na Adapciaka. Po zakończeniu naboru system wysyła powiadomienia wewnętrzne (F12, F15, F17).

„Akademiki” umożliwiają złożenie, zmianę i wycofanie wniosku w edycji z aktywnym zgłoszeniem na I lub II stopień. Odbiór sprawdza przydział po uruchomieniu kierunku, granicę 1800 miejsc, kolejność według odległości i pierwszeństwo wyboru domu według punktacji. W widoku pracowników są liczby i promień najbliższego przydziału. Warunki sprawdzają testy `admissions/test_housing.py` (rozszerzenie F12, F14 i F17).

## Zmiany w wersji 0.5

Profil ma oddzielny, opcjonalny adres do powiadomień, akcje przy każdym dokumencie oraz usuwanie pojedynczych wyników (F05, F07, F17). Wysyłka SMTP używa osobnej kolejki, gdy administrator skonfiguruje pocztę. W menu widać stan nieodczytanych powiadomień. Po ślubowaniu podgląd legitymacji ma półroczną ważność od 1 października (F14). Akademiki mają lokalne podkłady mapowe, a Pulpit karuzelę zdjęć i odnośniki do mediów PK (F12, N06).

## Zmiany w wersji 0.7.0

N07 zmieniono decyzją zespołu z 17.11.2026 na powtarzalny pomiar lokalnego katalogu opisany w tabeli. Poprzedni cel 50 równoczesnych sesji i 100 tys. zgłoszeń nie jest kryterium odbioru tej wersji. Pomiary SQL nadal używają 100 tys. rekordów, a test współbieżności HTTPS jest niezależnym sprawdzeniem.

N10 uzupełnia model logiczny 6NF dla wszystkich tabel, dowód rozkładów i pomiar denormalizacji wraz z ceną utrzymania. ContactAnchor oraz trzy relacje faktów zastępują fizyczną tabelę CandidateContact; widok zachowuje kontrakt aplikacji. Pełna baza fizyczna celowo zawiera wieloatrybutowe relacje operacyjne, obrazy historyczne i projekcje odczytu.

Dokumenty: database/NORMALIZACJA.md, database/POSTGRESQL-MECHANIZMY.md, database/MODELE.md oraz architecture/DECYZJE-ARCHITEKTURY.md.

## Zmiany w wersji 0.8.0

F03 obejmuje „Poznaj wykładowców”, dostępne dla gościa i wszystkich ról: wybór jednego z ośmiu wydziałów, symbole i kolory wydziałów, mapa sylwetek, animowane wyróżnienie wybranej osoby, przykładowe zajęcia i kierunek, zainteresowania, dorobek i wiadomość do kandydata. Publiczne źródło RAD-on ma odnośnik, a sylwetki mają jawnie fikcyjne dane.

W 0.8.1 każdy wydział ma 2 lub 3 sylwetki (18 łącznie). Przy 1280×800 selektory wydziałów mieszczą się w jednym rzędzie, a po zmianie osoby przewinięcie do góry odsłania cały profil. F07 obejmuje komunikat „Podpięto z profilu” i równe wymiary akcji przy plikach. Karta akademików pokazuje liczbę budynków i miejsc z danych edycji.

F07 doprecyzowuje widoczność plików w szkicu: dokumenty z profilu można podejrzeć przed złożeniem, a przelew dodać bezpośrednio przy jego wierszu. Brak samego przelewu nie jest opisywany jako brak świadectwa. Test Qt przechodzi dodanie, zastąpienie, podgląd danych i złożenie zgłoszenia oraz potwierdza zachowanie wersji.

## Rozszerzenie w wersji 1.1 (zgodne z F01–F20 i N01–N10)

Dodano **Portal Webowy** (`web/`, Django Templates + HTMX + Alpine.js, bez Node.js, działający także bez dostępu do Internetu) serwowany bezpośrednio przez ten sam serwer WSGI obok `/api/*`, korzystający z istniejących usług `admissions/` oraz istniejącej tabeli `admissions_session` (w wydaniu v1.1 bez zmian w schemacie bazy; późniejsze rozszerzenie portalu dodało migracje `0012–0013` przy pełnym zachowaniu modelu 6NF z N02/N10).

- Gość, Kandydat i Komisja mogą realizować cały proces rekrutacji w przeglądarce (telefon/komputer) bez instalowania aplikacji desktopowej; sesja webowa używa ciasteczka `HttpOnly; SameSite=Lax` i ochrony CSRF, a konto administratora jest zablokowane na portalu webowym i obsługiwane wyłącznie w aplikacji desktopowej.
- Z interfejsu desktopowego usunięto starsze przyciski ręcznego eksportu/importu plików `.json` (`Polaczenie-RekrutacjaPK.json`), zachowując w pełni ekran startowy (N05), HTTPS z prywatnym CA w LAN (N03), wykrywanie UDP, parowanie kodem oraz wszystkie widoki i testy odbiorcze Qt (N06, F03, F07).
- Dodano obsługę publicznego adresu HTTPS (weryfikowanego standardowym TLS `verify=True`, m.in. przez opcjonalny tunel `cloudflared` uruchamiany z zakładki Administracja lub stały adres `Tailscale Funnel`), kody QR w panelu hosta oraz administracyjne narzędzia interwencyjne (wyszukiwanie kont, zakładanie oddzielnych kont pracowników uczelni i przełączanie ról wyłącznie w obrębie ról pracowniczych Komisja ↔ Administrator bez możliwości przekształcania kandydata w pracownika, generowanie nowego jednorazowego kodu odzyskiwania, awaryjne wyłączenie TOTP i wylogowanie sesji z pełnym zapisem w `AuditEvent`).
- Wzmocniono zabezpieczenia HTTP i portalu webowego (nagłówki `Content-Security-Policy`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` dla widoków prywatnych i plików, walidacja przekierowań `next`, serwerowe logowanie demonstracyjne bez ujawniania hasła w kodzie HTML, wylogowanie wyłącznie przez `POST` z CSRF).
- Dodano w aplikacji desktopowej wizualną edycję kontekstową bezpośrednio na stronach (kierunki i czesne studiów płatnych, sylwetki i zdjęcia portretowe wykładowców, akademiki `DS1–DS4`, kalendarz harmonogramu tur w fazie planowania z zachowaniem F04 oraz tryb edycji dla „Odkryj PK”, „Życie na PK” i „Poznaj Kraków”) oraz uproszczone centrum **Administracja → Treści i katalog** (slajdy karuzeli pulpitu, linki uczelniane i plany wydziałów). Treści i zoptymalizowane grafiki (JPG/PNG po re-enkodowaniu Pillow, bez EXIF i bez SVG) przechowywane są w `runtime/editorial.json` oraz `runtime/editorial_media/` bez zmian w schemacie PostgreSQL (N02/N10), udostępniane przez `/api/editorial` i `/api/editorial/media/`, logowane w `AuditEvent` i objęte kopią zapasową ZIP + SHA-256.

## Mierzalne wskaźniki jakości i progi decyzyjne (PASS / FAIL)

Poniższa tabela uszczegóławia wymagania niefunkcjonalne `N01–N10` do postaci jednoznacznych, mierzalnych progów pozwalających automatycznie rozstrzygnąć, czy system spełnia kryteria jakości:

| Obszar (ID) | Metryka / Kryterium | Stan pożądany (Szybkie / Bezpieczne) | Próg akceptacji (PASS) | Stan nieakceptowalny (Wolne / Niebezpieczne — FAIL) | Sposób weryfikacji |
|---|---|---|---|---|---|
| **Wydajność odczytu (`N07`)** | Czas odpowiedzi `GET /api/catalog` (58 ofert, 30 prób, 5 rozgrzewek) | P95 ≤ 500 ms | **P95 ≤ 2000 ms** | P95 > 2000 ms | `tools/e2e_smoke.py` + `GET /gateway/metrics` |
| **Wydajność zapisu (`N07`)** | Czas pojedynczego żądania `POST /api/action` (złożenie / weryfikacja) | P95 ≤ 300 ms | **P95 ≤ 1000 ms** | P95 > 1000 ms | `GET /gateway/metrics` (`X-Response-Time-Ms`) |
| **Wydajność portalu Web (`N07`)** | Czas generowania strony HTML przez `pk-api-gateway → pk-web-client` (TTFB) | P95 ≤ 400 ms | **P95 ≤ 1500 ms** | P95 > 1500 ms | `tools/test_microservices.py` + `/gateway/metrics` |
| **Wydajność Apache Kafka (`N07`)** | Opóźnienie End-to-End (`processed_at − occurred_at`) dla konsumenta zdarzeń | P95 ≤ 500 ms | **P95 ≤ 3000 ms** | P95 > 3000 ms | `GET /events/metrics` (`p95_latency_ms`) |
| **Bezpieczeństwo transportu (`N03`)** | Szyfrowanie połączeń sieciowych i nagłówki HSTS/OWASP | TLS 1.3 + 100% nagłówków | **TLS ≥ 1.2**, 100% `CSP`, `X-Frame-Options: DENY`, `nosniff`, `no-store` | Ruch niezaszyfrowany w sieci publicznej lub brak nagłówków ochronnych | `web/tests.py` + `tools/e2e_smoke.py --https` |
| **Bezpieczeństwo haseł i sesji (`N03`)** | Polityka haseł, żywotność sesji i 2FA | PBKDF2-SHA256, TOTP RFC 6238 | Hasło **≥ 10 znaków**, TTL sesji **≤ 4 h**, ciasteczko `HttpOnly; SameSite=Lax`, wylogowanie wyłącznie `POST + CSRF` | Hasło < 10 znaków, sesja bez wygasania, wylogowanie przez `GET` lub token w HTML | `admissions/tests.py` + `web/tests.py` |
| **Ochrona przed brute-force (`N03`)** | Rate-limiting logowania i brzegowy w API Gateway | Blokada natychmiast po przekroczeniu progu | **≤ 40 prób logowania / min** (IP + konto) oraz limit brzegowy Gateway → **HTTP 429** | Brak limitu lub brak zwrotu `HTTP 429` po przekroczeniu progu | `web/tests.py` + `tools/test_microservices.py` |
| **Izolacja danych i uploadów (`N03`)** | Kontrola dostępu (IDOR) i walidacja przesyłanych plików | 0 nieautoryzowanych dostępów | **100% odrzuceń IDOR (`401/403`)**, **100% odrzuceń `.svg`/`.exe` (`400`)**, 100% usunięcia EXIF przez Pillow | Jakikolwiek odczyt cudzych danych/plików albo przyjęcie `.svg`/`.exe` | `admissions/tests.py` + `web/tests.py` |
| **Higiena kodu i zależności (`N03`)** | Skan SAST (`bandit`) oraz podatności CVE (`pip-audit`) w CI | 0 podatności wszystkich poziomów | **0 podatności `HIGH` / `CRITICAL`** | ≥ 1 podatność `HIGH` lub `CRITICAL` | `.github/workflows/ci.yml` (`security-audit`) |
| **Niezawodność i kopie (`N08`, `N09`)** | Czas odtworzenia kopii (RTO), integralność i idempotencja Kafki | RTO ≤ 5 min, 0 duplikatów | **RTO ≤ 30 min**, **100% zgodności SHA-256**, **0 duplikatów** w `processed_events` przy powtórzeniu `event_id` | RTO > 30 min, niezgodna suma kontrolna lub zduplikowane zdarzenie | `tools/e2e_smoke.py` + `tools/test_microservices.py` |
| **Użyteczność i dostępność (`N06`)** | Czytelność układu i kontrast UI | WCAG AAA, 375–1920 px | Kontrast **WCAG AA ≥ 4,5:1**, brak nakładania przy **≥ 1280×800** (Desktop) i **≥ 375 px** (Web) | Rozjechane widoki lub ucięte pola formularza | `tools/ui_smoke.py` + zrzuty weryfikacyjne |

## Rozszerzenie w wersji 2.0 (Architektura mikroserwisowa, Apache Kafka i CI/CD)

Przy zachowaniu pełnej zgodności z wymaganiami `F01–F24`, `N01–N10`, modelem 6NF (`N02`/`N10`, migracje `0001–0013`) oraz działającym pakietem Windows (`N05`), wdrożono pełną warstwę rozproszoną i automatyzację SDLC:
- **4 niezależne mikroserwisy** z osobnymi `Dockerfile`, `requirements.txt` i plikami `VERSION`: `pk-api-gateway` (`microservices/api-gateway/`), `pk-web-client` (`microservices/client-service/` — zero dostępu do bazy), `pk-admissions-core` (`microservices/admissions-service/`) oraz `pk-notification-audit` (`microservices/notification-audit-service/` — własna baza danych *Database per Service*).
- **Komunikacja przez Apache Kafka 3.9 (KRaft):** bezpieczny transakcyjnie producent zdarzeń domenowych w `admissions/kafka_events.py` (`transaction.on_commit`), konsument z idempotencją po `event_id`, DLQ (`pk.admissions.dlq`) i pomiarem opóźnień P95, spinane przez `docker-compose.yml`.
- **Konteneryzacja per klient i CI/CD:** szablon dedykowanego stosu kontenerów `docker-compose.tenant.yml` + `tools/provision_tenant.py` oraz automatyczny potok GitHub Actions `.github/workflows/ci.yml` (`core-tests`, `microservices-tests`, `security-audit`, `docker-build`).
- Pełna dokumentacja uzupełniająca: [ARCHITEKTURA-MIKROSERWISY.md](architecture/ARCHITEKTURA-MIKROSERWISY.md), [CYKL-ZYCIA-I-TESTOWANIE.md](architecture/CYKL-ZYCIA-I-TESTOWANIE.md), [KONTEKST-BIZNESOWY-I-RYZYKA.md](architecture/KONTEKST-BIZNESOWY-I-RYZYKA.md).

## Rozszerzenie portalu i obsługi kandydatów (F21–F24)

| Obszar | Kryterium weryfikacji |
|---|---|
| F01, F02, F22, N03 · Konto i blokada | Zmiana hasła wymaga aktualnego hasła. Po zapisie działa bieżąca sesja i wygasają pozostałe. Blokada w panelu administratora (`F22`) kończy sesje, odrzuca nowe logowania i zapisuje powód w audycie. |
| F03, F06, N06 · Katalog i formularze | Akcja utworzenia szkicu jest u góry dostępnej oferty. Przy szerokości 375 px główne widoki kandydata i komisji pozostają czytelne bez poziomego przesuwania całej strony. Po sugestii Geoportalu formularz zachowuje wpisany adres, a przycisk zmienia kod pocztowy. |
| F21, N06 · Motyw jasny/ciemny | Kandydat i komisja w portalu oraz administrator w aplikacji desktopowej mogą wybrać jasny lub ciemny motyw (`F21`). Po ponownym zalogowaniu widoczny jest motyw zapisany na tym koncie. Oba motywy zachowują oznaczenia kolorystyczne wydziałów. |
| F23 · Ponowne złożenie z aktualnymi wynikami | Po zwrocie lub odrzuceniu kandydat po aktualizacji wyników w profilu widzi w podglądzie i składa nowe zgłoszenie z bieżącymi wynikami (`F23`). |
| F16, F24 · Pokrewne kierunki | W trakcie naboru panel złożonego zgłoszenia na I stopień może wskazać do trzech innych kierunków z tej edycji (`F24`). Dla każdej propozycji widać wspólną dopuszczoną kwalifikację zawodową. Stan zapisów podaje karta oferty. |
| F17 · Powiadomienia | Odczyt zmienia stan wyłącznie wybranej wiadomości kandydata i aktualizuje licznik. Nowe powiadomienia rekrutacyjne, mieszkaniowe i odpowiedzi komisji prowadzą do odpowiedniego miejsca w portalu. |
| F18, N02 · Moderacja | Administrator może usunąć zgłoszenie spoza publikacji w trwającym naborze. Zgłoszenie z opublikowanej listy można wycofać, zachowując pozycję i wersję listy. Zakończone rozstrzygnięcia pozostają w archiwum. |
| F19 · Eksport | Komisja i administrator pobierają potwierdzone miejsca dla wybranej oferty z widoku list. Eksport obejmuje dane przewidziane w F19. |
| FAQ, N03, N08 · Kontakt | Gość czyta FAQ. Kandydat widzi własną rozmowę, a komisja odpowiada w rozpoczętym wątku. Portal sprawdza nowe wiadomości co trzy sekundy. Ranking sprawdza stan co pięć sekund i zachowuje tabelę, gdy wynik odczytu jest identyczny. |

Migracja `0012` dodaje cele powiadomień i tabelę wiadomości `admissions_supportmessage`, a migracja `0013` pole preferencji motywu `admissions_user.theme` z ograniczeniem `CHECK`. Oba rozszerzenia używają istniejących kont oraz sesji. Modele operacyjne (41 tabel) i referencyjny rozkład 6NF (204 fakty) znajdują się w `database/models/`. Testy brzegowe portalu obejmuje `web/tests.py`.
