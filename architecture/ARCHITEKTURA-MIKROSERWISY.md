# Architektura mikroserwisowa całej uczelni, dekompozycja monolitu i Apache Kafka

Dokument opisuje ewolucję systemu **Rekrutacja PK** od monolitu modułowego (v1.0) do architektury rozproszonej opartej na **niezależnych mikroserwisach, brokerze Apache Kafka oraz konteneryzacji dedykowanej per klient**.

Diagramy uzupełniające:
- [mikroserwisy-kafka.puml](models/mikroserwisy-kafka.puml) — topologia 4 wdrożonych mikroserwisów, Kafki i 8 usług docelowych całej uczelni;
- [klasy-mikroserwisy.puml](models/klasy-mikroserwisy.puml) — diagram klas UML z metodami dla warstwy Gateway, klienta, Kafki i strategii punktacji;
- [konteneryzacja-klient.puml](models/konteneryzacja-klient.puml) — izolowana konteneryzacja dedykowana pod konkretnego klienta;
- [../microservices/notification-audit-service/erd.mmd](../microservices/notification-audit-service/erd.mmd) oraz [../database/models/model.mmd](../database/models/model.mmd) — niezależne diagramy ERD (wzorzec *Database per Service*).

---

## 1. Uzasadnienie dekompozycji monolitu (od v1.0 do v2.0)

W wersji 1.0 ([DECYZJE-ARCHITEKTURY.md](DECYZJE-ARCHITEKTURY.md), ADR-02) zespół świadomie zbudował **monolit modułowy** (Django/DRF + PostgreSQL + PySide6), co pozwoliło szybko dostarczyć spójny transakcyjnie proces kwalifikacji (`F01–F20`, 6NF w `N10`) przy dwuosobowym zespole.

Wraz ze wzrostem wymagań (otwarty dostęp webowy w przeglądarce dla kandydatów bez instalacji aplikacji, niezależne skalowanie warstwy prezentacji, integracja zdarzeniowa z pozostałymi systemami uczelni oraz perspektywa wdrażania systemu w innych uczelniach) zidentyfikowano 4 ograniczenia monolitu:
1. **Wspólny cykl życia klienta webowego i jądra transakcyjnego** — każda zmiana UI wymagała ponownego budowania i wdrażania procesu z dostępem do bazy danych i wrażliwych danych (PESEL).
2. **Asymetryczne obciążenie w szczycie naboru** — tysiące odczytów katalogu i portalu informacyjnego współdzieliły pulę wątków z krytycznymi zapisami komisji i publikacją rankingów.
3. **Sprzężenie powiadomień, audytu i analityki z bazą operacyjną** — równoległy wątek `email_dispatcher` działał wewnątrz procesu serwera API, utrudniając skalowanie horyzontalne i niezależną integrację z Dziekanatem czy hurtownią BI.
4. **Brak bramy brzegowej (Entry Point)** — brak jednego punktu egzekwowania korelacji zapytań (`X-Request-ID`), centralnego rate-limitingu i agregacji stanu usług.

### Zastosowana metodologia dekompozycji
1. **Analiza granic domenowych (DDD — Bounded Contexts):** oddzielenie strefy brzegowej (*Edge/Gateway*), prezentacji (*Web Client*), jądra transakcyjnego (*Admissions Core*) oraz efektów ubocznych i audytu (*Notification & Audit*).
2. **Wzorzec *Strangler Fig*:** stopniowe wydzielanie niezależnych kontenerów bez przerywania działania istniejącego systemu (lokalny pakiet Windows `Uruchom.bat` i 84 testy regresyjne nadal działają bez zmian).
3. **Wzorzec *Database per Service*:** każdy mikroserwis domenowy posiada wyłącznie własną bazę w izolowanej sieci wewnętrznej (`admissions-db-net` dla `pk-admissions-core` oraz `audit-db-net` dla `pk-notification-audit`). Mikroserwisy brzegowe (`pk-api-gateway`, `pk-web-client`) mają **zero dostępu do baz danych**.
4. **Komunikacja hybrydowa:**
   - **Synchroniczna (HTTP/JSON przez API Gateway):** żądania wymagające natychmiastowej odpowiedzi i silnej spójności ACID (logowanie, podgląd katalogu, utworzenie/złożenie zgłoszenia, publikacja rankingu).
   - **Asynchroniczna (Apache Kafka — Commit-Safe Event Publishing):** zdarzenia domenowe publikowane przez `transaction.on_commit` w `admissions/kafka_events.py`, gwarantujące brak „fantomowych” komunikatów w razie wycofania transakcji PostgreSQL.

---

## 2. Katalog wszystkich docelowych mikroserwisów całej uczelni (12 usług)

W ramach projektu wdrożono obowiązkowe minimum oraz kompletny przepływ zdarzeń dla części rekrutacyjnej (**4 niezależne mikroserwisy + Apache Kafka**), natomiast pozostałe **8 mikroserwisów** stanowi spójną architekturę docelową całej uczelni.

| # | Mikroserwis | Status | Obszar / Odpowiedzialność | Własny magazyn danych | Główne kontrakty / Tematy Apache Kafka |
|---|---|---|---|---|---|
| 1 | **`pk-api-gateway`** (`microservices/api-gateway/`) | **Zaimplementowany** (`v1.0.0`) | Punkt wejścia (Entry Point): routing *Strangler Fig*, `X-Request-ID`, brzegowy rate-limit (`429`), nagłówki OWASP, ochrona Zero-Trust `/events/*` (blokada `/events/ingest` z zewnątrz, autoryzacja `/events/recent` z izolacją `actor_id` i `/events/dlq` tylko dla personelu), `/gateway/health`, `/gateway/metrics`. | Brak (bezstanowy) | REST proxy: `/api/*` i formularze *Strangler Fig* → Core, `/events/*` → Audit, portal publiczny/pulpit → Web Client. |
| 2 | **`pk-web-client`** (`microservices/client-service/`) | **Zaimplementowany** (`v1.0.0`) | Mikroserwis części klienckiej (portal przeglądarkowy Gość / Kandydat / Komisja, wspólna sesja `pk_session` z Core). Zero dostępu do baz danych. | Brak (bezstanowy, ciasteczko `pk_session` `HttpOnly`) | Wywołuje wyłącznie `pk-api-gateway` (`/api/*`, `/events/recent`). |
| 3 | **`pk-admissions-core`** (`microservices/admissions-service/`) | **Zaimplementowany** (`v1.1.0`) | Jądro domenowe rekrutacji: katalog, profile, punktacja `WR` (`Decimal`), tury, publikacja rankingów, akademiki, CMS oraz formularze w trakcie migracji *Strangler Fig*. Migracje jako `pk_owner`, runtime jako `pk_app` (`ADR-05`). | Własny **PostgreSQL 17** (`admissions-db`, schemat 6NF) + wolumen plików | **Producent Kafki:** `pk.admissions.applications`, `.rankings`, `.housing`, `.editorial`, `.audit`. |
| 4 | **`pk-notification-audit`** (`microservices/notification-audit-service/`) | **Zaimplementowany** (`v1.0.0`) | Konsument zdarzeń Kafki: idempotentny dziennik audytu, wysyłka powiadomień, obsługa DLQ, pomiar opóźnień P95 w ms, uwierzytelnianie wewnętrzne `X-Internal-Token` (*fail-closed*). | Własny **PostgreSQL 17** (`audit-db` / lokalnie SQLite) | **Konsument Kafki** (`group: pk-notification-audit-v1`); DLQ: `pk.admissions.dlq`; REST: `/events/*`. |
| 5 | `pk-iam-sso` | *Zaprojektowany* | Centralna tożsamość uczelni (OIDC/SAML2, CAS, konta studenckie i pracownicze, TOTP). | Własny PostgreSQL / LDAP | Wydawanie tokenów JWT walidowanych w `pk-api-gateway`; publikacja `iam.account.activated`. |
| 6 | `pk-catalog-cms` | *Zaprojektowany* | Wydzielony z jądra publiczny katalog kierunków, sylabusy, treści redakcyjne („Odkryj PK”, „Poznaj Kraków”, wykładowcy) i CDN grafik. | Własny PostgreSQL + S3/R2 | Odczyt wysoko-skalowalny `GET /catalog/*`; publikacja `catalog.offer.updated`. |
| 7 | `pk-documents-vault` | *Zaprojektowany* | Skarbiec plików (świadectwa, dyplomy, zdjęcia legitymacyjne), skanowanie antywirusowe i podpisywane URL-e czasowe. | Object Storage (S3/R2) + baza metadanych | `POST /vault/upload`; publikacja `documents.virus_scan.completed`. |
| 8 | `pk-housing-service` | *Zaprojektowany* | Wydzielona domena Osiedla Studenckiego (DS1–DS4), geokodowanie Geoportal, przydział miejsc i rozliczenia zakwaterowania. | Własny PostgreSQL | Konsument `pk.admissions.rankings` (`campaign.finalized`); producent `housing.allocated`. |
| 9 | `pk-deans-office` | *Zaprojektowany* | Dziekanat i tok studiów: immatrykulacja przyjętych, nadawanie numeru albumu, zapisy na semestry, dyplomy. | Własny PostgreSQL | **Konsument** `pk.admissions.applications` (`oath_taken`) i `.rankings`; zastępuje obecny eksport CSV. |
| 10 | `pk-finance-billing` | *Zaprojektowany* | Automatyczne księgowanie opłat rekrutacyjnych (85 zł), czesnego niestacjonarnego/PG i stypendiów (integracja z bankiem/PayU). | Własny PostgreSQL | Konsument `pk.admissions.applications`; producent `finance.payment.confirmed`. |
| 11 | `pk-didactics-lms` | *Zaprojektowany* | Plany zajęć wydziałów, grupy dziekańskie oraz provisioning kursów w uczelnianym LMS (Moodle/Teams). | Własny PostgreSQL | Konsument `deans.student.enrolled` (z `pk-deans-office`). |
| 12 | `pk-research-analytics` | *Zaprojektowany* | Synchronizacja dorobku naukowego z publicznym API RAD-on / POL-on oraz hurtownia BI (statystyki naborów wieloletnich). | Hurtownia kolumnowa / ClickHouse | Konsument wszystkich tematów `pk.admissions.*` (read-only CQRS analytics). |

---

## 3. Komunikacja zdarzeniowa z użyciem Apache Kafka

Zastosowano **Apache Kafka 3.9 w trybie KRaft** (bez dodatkowego kontenera ZooKeeper — niższe zużycie RAM i prostsza administracja).

### Tematy i klucze partycjonowania
| Temat Kafka | Zdarzenia domenowe | Klucz partycji | Cel biznesowy |
|---|---|---|---|
| `pk.admissions.applications` | `application.*`, `oath.*`, `document.*` | `{tenant_id}:{application_id}` | Zachowanie ścisłej kolejności stanów pojedynczego zgłoszenia (szkic → złożenie → weryfikacja → ślubowanie). |
| `pk.admissions.rankings` | `publication.*`, `campaign.*`, `offer.*` | `{tenant_id}:{offer_or_campaign_id}` | Powiadomienie konsumentów o ogłoszeniu wyników i zamknięciu naboru. |
| `pk.admissions.housing` | `housing.*`, `dormitory.*` | `{tenant_id}:{entity}` | Obsługa wniosków o akademiki i zmian puli miejsc. |
| `pk.admissions.editorial` | `editorial.*`, `program.*` | `{tenant_id}:{section_or_program}` | Unieważnianie cache i audyt zmian treści CMS/cen studiów płatnych. |
| `pk.admissions.audit` | `account.*`, `profile.*`, `backup.*` | `{tenant_id}:{user_id}` | Zdarzenia bezpieczeństwa (rejestracja, TOTP, interwencje administratora, kopie). |
| `pk.admissions.dlq` | Uszkodzone / niepoprawne komunikaty | — | *Dead Letter Queue* — izolacja błędów parsowania bez blokowania partycji konsumenta. |

### Kontrakt koperty zdarzenia (wersja `1.0`)
Każdy komunikat JSON publikowany przez `admissions/kafka_events.py` posiada jednolitą strukturę:
```json
{
  "event_id": "UUIDv4",
  "schema_version": "1.0",
  "topic": "pk.admissions.applications",
  "event_type": "application.submitted",
  "occurred_at": "2027-06-04T08:00:00+00:00",
  "source_service": "pk-admissions-core",
  "tenant_id": "pk",
  "partition_key": "pk:1046",
  "entity": "1046",
  "actor_id": 2,
  "actor_role": "candidate",
  "audit_id": 412,
  "payload": {}
}
```
Konsument `pk-notification-audit` gwarantuje **idempotencję** (klucz główny `event_id` w tabeli `processed_events`), co bezpiecznie realizuje semantykę dostarczenia *at-least-once* bez duplikowania powiadomień.

---

## 4. Niezależny cykl życia komponentów

Każdy z 4 mikroserwisów jest wydzieloną jednostką mogącą być budowaną, wersjonowaną, testowaną i wdrażaną niezależnie:
- `microservices/api-gateway/` — własne `VERSION`, `requirements.txt`, `Dockerfile`, `wsgi.py`;
- `microservices/client-service/` — własne `VERSION`, `requirements.txt`, `Dockerfile`, `wsgi.py`;
- `microservices/admissions-service/` — własne `VERSION`, `requirements.txt`, `Dockerfile`, `entrypoint.sh`;
- `microservices/notification-audit-service/` — własne `VERSION`, `requirements.txt`, `Dockerfile`, `schema.sql`, `erd.mmd`, `wsgi.py`.

Uruchomienie całego klastra jednym poleceniem:
```bash
docker compose up --build
```
Po uruchomieniu:
- Portal kliencki: `http://localhost:8080/`
- Agregacja stanu mikroserwisów: `http://localhost:8080/gateway/health`
- Metryki wydajności bramy: `http://localhost:8080/gateway/metrics`
- Metryki konsumenta Kafki (opóźnienia P95, DLQ, idempotencja): `http://localhost:8080/events/metrics`

---

## 5. Szansa rozwoju: konteneryzacja dedykowana pod konkretnego klienta

W przeciwieństwie do współdzielonej bazy wielodostępnej (*shared-database multi-tenancy* z `tenant_id`), która niesie wysokie ryzyko wycieku danych osobowych (PESEL, skany świadectw) pomiędzy uczelniami, zastosowana architektura kontenerowa otwiera strategiczną **szansę komercyjnego i organizacyjnego rozwoju** — model **dedykowanych kontenerów per klient** (*Dedicated-Container SaaS / Managed Admissions*):

- **Pełna izolacja RODO i bezpieczeństwa:** każda uczelnia (lub nawet odrębna szkoła doktorska) otrzymuje osobne, odizolowane sieci Docker (`edge-net`, `mesh-net`, `admissions-db-net`, `audit-db-net`), własną bazę PostgreSQL 17, własny wolumen dokumentów i własne klucze szyfrowania (`PK_SECRET_KEY`).
- **Niezależne wersjonowanie i personalizacja:** uczelnia A może pracować na stabilnym obrazie `pk-admissions-core:1.1.0`, podczas gdy uczelnia B testuje niestandardowy wariant punktacji w obrazie `pk-admissions-core:1.2.0-custom` — bez ryzyka regresji u pozostałych klientów.
- **Elastyczne skalowanie sezonowe:** w szczycie naboru (lipiec) można zwiększyć zasoby lub liczbę replik kontenerów `pk-web-client` i `pk-api-gateway` wyłącznie dla tej uczelni, która ma akurat dzień zamknięcia zapisów.
- **Gotowa automatyzacja w repozytorium:** szablon [../docker-compose.tenant.yml](../docker-compose.tenant.yml), wzór [../.env.tenant.example](../.env.tenant.example) oraz generator [../tools/provision_tenant.py](../tools/provision_tenant.py) pozwalają szybko uruchomić instancję dla nowego klienta:
  ```bash
  python tools/provision_tenant.py --tenant uczelnia_b --port 8082 --domain rekrutacja.uczelnia-b.edu.pl
  docker compose -p pk-tenant-uczelnia_b --env-file .env.tenant-uczelnia_b -f docker-compose.tenant.yml up -d --build
  ```
