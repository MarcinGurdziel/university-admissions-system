# Kontekst biznesowy, interesariusze, rozwój i analiza ryzyka

Dokument uzupełnia techniczne decyzje architektoniczne ([DECYZJE-ARCHITEKTURY.md](DECYZJE-ARCHITEKTURY.md)) o analizę wartości biznesowej systemu **Rekrutacja PK**, mapę interesariuszy, perspektywy rozwoju oraz rozszerzoną analizę ryzyk biznesowych, prawnych i rozproszonych.

---

## 1. Wartość biznesowa — co system robi szybciej, łatwiej i taniej

System rekrutacji wspiera kluczowy proces biznesowy uczelni wyższej (pozyskanie studentów, od którego bezpośrednio zależy finansowanie dydaktyki i uruchomienie kierunków).

| Wymiar | Proces tradycyjny / ręczny | Z systemem Rekrutacja PK | Mierzalna korzyść biznesowa |
|---|---|---|---|
| **Szybciej** | Ręczne przeliczanie punktów maturalnych `WR` w arkuszach kalkulacyjnych, ręczne układanie list rankingowych dla 58 ofert i ręczne wysyłanie decyzji. | Automatyczne deterministyczne wyliczanie `WR` (`Decimal`), ranking na żywo, zbiorcza weryfikacja zgłoszeń (`batch_operation`) i jednoklikowa publikacja list. | Skrócenie czasu kwalifikacji i publikacji tury z **kilku dni do pojedynczych minut**; natychmiastowe powiadomienia kandydatów. |
| **Łatwiej** | Papierowe teczki, wielokrotne składanie tych samych dokumentów na różne kierunki, kolejki w dziekanacie, brak informacji o statusie sprawy. | Portal webowy w przeglądarce (bez instalowania aplikacji, udostępniany w LAN lub przez tunel HTTPS na żądanie), profil kandydata z wielokrotnym użyciem dokumentów (`F07`), przejrzysta karta wyniku ze wzorem i jasne kroki po przyjęciu; wizualny CMS dla administratora. | Mniej błędów formalnych i telefonów do komisji; pełna przejrzystość decyzji (ograniczenie liczby odwołań). |
| **Taniej** | Wysoki koszt roboczogodzin komisji rekrutacyjnej przy ręcznym sprawdzaniu, koszt papieru/archiwizacji, brak możliwości ponownego wykorzystania oprogramowania w kolejnych latach bez pracy programisty. | Automatyzacja kontroli kompletności i opłat (`F08`), samodzielna edycja opisów, cen studiów płatnych, akademików i harmonogramu przez administratora (bez angażowania IT), praca lokalna z tunelem HTTPS bez kosztów stałego hostingu oraz gotowość kontenerowa na serwer uczelniany. | Niższy koszt obsługi jednego kandydata i wieloletnia użyteczność produktu bez kosztów licencyjnych (100% open-source stack). |

---

## 2. Mapa interesariuszy i ich cele

| Grupa interesariuszy | Rola w ekosystemie | Główne cele i oczekiwane korzyści | Potencjalne napięcia / wymagania krytyczne |
|---|---|---|---|
| **Kandydaci na studia** | Użytkownik końcowy (Portal Web) | Szybka rejestracja z telefonu/komputera, brak pobierania aplikacji, jasne zasady `WR`, transparentny wynik i informacja o akademikach. | Złożoność wymagań formalnych (PESEL, opłaty, terminy) vs prostota UX; szczyt ruchu tuż przed zamknięciem tury. |
| **Komisja rekrutacyjna** | Użytkownik operacyjny (Portal Web) | Sprawne sprawdzanie dokumentów i wpłat, operacje zbiorcze bez pomyłek, bezpieczna i nieodwracalna publikacja list, eksport przyjętych. | Szybkość masowej weryfikacji vs ścisła kontrola zgodności kwoty i wersji zdjęcia (`F07`, `F08`). |
| **Administratorzy IT / Dział Rekrutacji** | Operator systemu (Desktop Admin) | Samodzielna edycja treści, wykładowców, cen płatnych kierunków, grafiki i harmonogramu; szybka pomoc awaryjna (reset 2FA/odzyskiwanie); pewne kopie zapasowe. | Zdalna wygoda pracy z wielu komputerów vs twarda izolacja uprawnień (brak logowania admina w portalu webowym). |
| **Dziekanaty i Wydziały** | Odbiorca wyników rekrutacji | Otrzymanie czystej, zweryfikowanej listy przyjętych (obecnie eksport CSV, docelowo przez Apache Kafka), wiedza o spełnieniu minimum uruchomienia (`F15`). | Różne wymagania przedmiotowe i portfolio między 8 wydziałami przy wspólnym harmonogramie końcowym (`F04`). |
| **Władze uczelni (Rektorat / Sponsor)** | Decydent biznesowy | Terminowe wypełnienie limitów miejsc, wiarygodny wizerunek nowoczesnej uczelni, odporność na odwołania prawne (audyt `F18`), przewidywalny TCO. | Ograniczony budżet IT vs oczekiwana niezawodność i nowoczesny wygląd. |
| **Inspektor Ochrony Danych (IOD / RODO)** | Nadzór prawny i bezpieczeństwa | Ochrona danych wrażliwych (PESEL w oddzielnej tabeli, prywatne pliki poza publicznym WWW, minimalizacja danych w eksporcie, pełny audyt dostępu). | Wygoda udostępniania danych vs zasada minimalizacji uprawnień (`pk_app`, szyfrowanie TLS, izolacja baz per klient). |
| **Kwestura / Dział Finansowy** | Kontrola opłat | Jednoznaczna weryfikacja wpłat opłaty rekrutacyjnej (85 zł) i spójna informacja o czesnym studiów płatnych. | Ręczne potwierdzanie przelewów (obecny etap) vs docelowa automatyzacja księgowania (`pk-finance-billing`). |

---

## 3. Perspektywy dalszego rozwoju (Roadmapa)

1. **Faza 1 — Wdrożona (v1.0 → v2.0):**
   - Pełny proces rekrutacji I/II stopnia i studiów podyplomowych + akademiki + wizualny CMS z grafikami.
   - Wydzielenie 4 niezależnych mikroserwisów (`pk-api-gateway`, `pk-web-client`, `pk-admissions-core`, `pk-notification-audit`), komunikacja zdarzeniowa **Apache Kafka (KRaft)**, automatyczne CI/CD (GitHub Actions) oraz konteneryzacja per klient (`docker-compose.tenant.yml`).
2. **Faza 2 — Integracja uczelniana (średnioterminowa):**
   - Podłączenie mikroserwisów `pk-deans-office` (automatyczna immatrykulacja po zdarzeniu `oath_taken` z Kafki zamiast ręcznego eksportu CSV) oraz `pk-finance-billing` (automatyczne rozliczanie płatności online).
   - Integracja z centralnym SSO uczelni (`pk-iam-sso`: CAS / OIDC) oraz cykliczna synchronizacja rzeczywistych sylwetek prowadzących z publicznym API **RAD-on / POL-on**.
3. **Faza 3 — Rozwój produktowy (szansa biznesowa — dedykowane kontenery per klient):**
   - Uruchomienie platformy **„Rekrutacja-as-a-Service”** oferującej innym uczelniom i szkołom doktorskim w pełni odizolowany stos kontenerów (`docker-compose.tenant.yml` / Kubernetes namespace per uczelnia).
   - Pozwala to skalować produkt na wiele instytucji bez ryzyka mieszania danych RODO w jednej bazie, z możliwością utrzymywania indywidualnych reguł punktacji i brandingu dla każdego klienta.

---

## 4. Rozszerzona analiza ryzyk i ograniczeń

Poniższa tabela rozszerza ilościową analizę ryzyk technicznych z [DECYZJE-ARCHITEKTURY.md](DECYZJE-ARCHITEKTURY.md#L85-L93) o ryzyka **biznesowe, prawne (RODO) oraz rozproszone (mikroserwisy i Apache Kafka)**.

| Kategoria | Ryzyko | Prawdop. | Wpływ | Działania zapobiegawcze i mitygacja (wdrożone / planowane) |
|---|---|---|---|---|
| **Prawne / RODO** | Wyciek danych wrażliwych kandydatów (PESEL, skany dokumentów) lub dostęp nieuprawniony (IDOR). | Niskie | Krytyczny | Izolacja `CandidateIdentity`, prywatne serwowanie plików za sesją, rola DB `pk_app`, `CSP`/`no-store`/HTTPS, testy bezpieczeństwa w CI (`bandit`, `pip-audit`, testy IDOR), izolacja baz per klient w kontenerach. |
| **Biznesowe** | Zmiana regulaminu lub wzorów punktacji przez Senat uczelni w trakcie roku akademickiego. | Średnie | Wysoki | Wzorzec Strategii w `admissions/domain.py` + wersjonowanie `Offer.rule_version` (nowe reguły nie zmieniają historycznych publikacji) + konteneryzacja wersji per klient. |
| **Biznesowe / Obciążeniowe** | Gwałtowny szczyt ruchu w ostatnich godzinach zamykania tury (setki jednoczesnych wysłań). | Wysokie | Wysoki | Niezależne skalowanie bezstanowych kontenerów `pk-web-client` i `pk-api-gateway`, brzegowy rate-limiting (`429`), idempotencja tworzenia zgłoszeń (`UNIQUE(candidate, offer)`), asynchroniczne odciążenie powiadomień przez Kafkę. |
| **Rozproszone (Kafka)** | Duplikacja lub uszkodzenie komunikatu w Apache Kafka (semantyka *at-least-once*) albo chwilowa niedostępność brokera. | Średnie | Średni | Idempotencja po `PRIMARY KEY (event_id)` w `pk-notification-audit` (0 duplikatów), izolacja uszkodzonych ładunków w `dead_letter_events` i temacie `pk.admissions.dlq`, `transaction.on_commit` w producencie (brak fantomowych zdarzeń po rollbacku). |
| **Zewnętrzne zależności** | Awaria lub zmiana API zewnętrznego (Geoportal GUGiK do geokodowania, RAD-on, SMTP). | Średnie | Niski | Izolacja integracji za timeoutami, praca offline z zapisanymi współrzędnymi i lokalnymi mapami `<canvas>`, nieblokujące powiadomienia wewnętrzne w aplikacji. |
| **Organizacyjne** | Opór pracowników komisji przed nowym narzędziem lub błędy obsługi przy wdrożeniu. | Średnie | Średni | Spójny interfejs webowy bez instalacji, tryb demonstracyjny z 1045 przykładowymi zgłoszeniami do szkoleń, instrukcja użytkownika i podgląd operacji zbiorczych przed zatwierdzeniem. |

### Jawne ograniczenia projektu
- Ślubowanie, legitymacja studencka, opłaty rekrutacyjne oraz sylwetki wykładowców mają charakter demonstracyjny (nie łączą się z bankiem ani z produkcyjnym POL-on/USOS).
- W wersji demonstracyjnej pojedynczego hosta nie deklarujemy SLA 99,9% ani klastra HA — produkcyjne wdrożenie wysokiej dostępności wymaga wielowęzłowego klastra (np. Kubernetes / zarządzany PostgreSQL + zarządzana Kafka) oraz kopii poza hostem (off-site backup).
- W bieżącym wdrożeniu projekt świadomie rezygnuje z płatnego/zewnętrznego hostingu 24/7: serwer działa lokalnie na komputerze operatora, a zdalny dostęp przez Internet dla kandydatów, komisji i zdalnych administratorów uruchamiany jest na żądanie przez tunel HTTPS (Cloudflare Quick Tunnel / Tailscale Funnel) w panelu administratora.
