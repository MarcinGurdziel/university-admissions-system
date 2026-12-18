# Połączenie klienta z serwerem

Problem biznesowy: komisja, kandydaci i administrator pracują równocześnie na jednym naborze. Każdy widzi te same zgłoszenia, publikacje i terminy. Laptop serwera przechowuje PostgreSQL, dokumenty i kopie. Klient odpowiada za prezentację; nie otrzymuje haseł do bazy ani prawa do samodzielnej zmiany wyniku.

```mermaid
flowchart LR
  A[Przeglądarka: Gość / Kandydat] -->|HTTPS + pk_session + CSRF| API
  B[Przeglądarka: Komisja] -->|HTTPS + pk_session + CSRF| API
  C[Desktop: Administrator] -->|HTTPS + Bearer + 2FA| API
  subgraph Serwer[Laptop serwera / Klaster Docker]
    API[Cheroot / Gunicorn + Django REST API + Portal Web] --> S[Usługi i reguły rekrutacji]
    S --> DB[(PostgreSQL: prywatna sieć / loopback)]
    S --> F[Prywatne dokumenty i media CMS]
    DB --> M[Kolejka i proces wysyłki]
    DB --> BK[Kopia bazy + plików + manifest SHA-256]
    F --> BK
  end
  M -->|SMTP| P[Poczta kandydata]
```

## Uruchomienie w tej samej sieci

1. Na laptopie przechowującym dane wybierz „Uruchom serwer dla zespołu”. Logowanie lokalnego użytkownika korzysta już z tej samej usługi HTTPS.
2. Otwórz **Administracja → Połączenie zespołu** i wybierz **Kopiuj kod**. Przekaż kod drugiej osobie do potwierdzenia tożsamości serwera.
3. Na drugim komputerze wybierz **Połącz z serwerem w sieci**, wskaż znaleziony serwer PK i wpisz kod. W razie braku wyników wpisz adres IPv4 i port z panelu serwera, np. `192.168.1.20:58443`. Aplikacja zapamiętuje certyfikat do następnych połączeń.
4. Zaloguj się własnym kontem albo użyj konta testowego z instalacji serwera. Na potrzeby pokazu hasło konta testowego można odczytać w PowerShellu w folderze zawierającym `RekrutacjaPK.exe` lub `start.py` poleceniem `(Get-Content -LiteralPath '.\runtime\local.json' -Raw | ConvertFrom-Json).demo_password`.

Połączenie wymaga dostępu do portu HTTPS hosta w sieci prywatnej. Wykrywanie używa UDP 58444. Przy zablokowanym UDP można wpisać adres ręcznie i użyć tego samego portu HTTPS. Gdy sieć izoluje urządzenia, oba komputery muszą przejść do sieci pozwalającej na komunikację. Po zmianie adresu uruchom ponownie tryb zespołowy, aby certyfikat zawierał nowy adres. Możesz ponownie wybrać serwer z listy, korzystając z zapamiętanego certyfikatu.

## Synchronizacja i współbieżność

Launcher uruchamia bazę, a następnie API. W trybie lokalnym system przydziela serwerowi API wolny port na interfejsie `127.0.0.1`. W trybie zespołowym serwer próbuje portu 58443 i prosi system o wolny port, jeśli pierwsze gniazdo jest niedostępne. Okno logowania korzysta z portu zgłoszonego po otwarciu gniazda.

Serwer posiada 12 wątków HTTP, klient wykonuje żądania w puli wątków Qt. Nie powoduje to równoległego zapisu bez kontroli: usługi używają transakcji PostgreSQL i blokad w kolejności nabór → oferta → zgłoszenie. Konserwatywna blokada naboru serializuje krytyczne zmiany i może ograniczać przepustowość; jej zawężenie wymaga osobnych pomiarów i testów.

`GET /api/state` podaje wersję zmian, czas serwera, czas demonstracyjny oraz aktywne tury. Klient odpytuje co 5 s i odświeża widoki z zachowaniem filtrów. Gdy użytkownik edytuje profil albo ma otwarty formularz, widzi informację o zmianie zamiast utraty wpisanych danych. Wiążąca walidacja terminu odbywa się ponownie w transakcji przy każdym zapisie. Ranking ma osobne odświeżanie co 5 s. Nie jest to transmisja WebSocket ani gwarancja aktualizacji w czasie rzeczywistym przy zerowym opóźnieniu.

Publikacja oraz utworzenie zgłoszenia są idempotentne. Ponowienie żądania po utracie odpowiedzi nie tworzy drugiej publikacji ani drugiego zgłoszenia. Operacja zbiorcza podaje wynik każdej pozycji; podgląd jest wycofywany w transakcji, a wykonanie ponownie sprawdza aktualny stan.

## HTTPS i TOTP

Serwer generuje własny urząd CA oraz certyfikat z nazwą hosta i jego lokalnymi adresami. Klient filtruje odpowiedzi wykrywania według identyfikatora uczelni, pobiera publiczny łańcuch certyfikatów i porównuje skrót CA z kodem z panelu. Przed otwarciem logowania weryfikuje certyfikat HTTPS i identyfikator uczelni odczytany z zaufanego serwera. Polecenie połączenia ze źródeł korzysta z Pythona 3.13, który odczytuje publiczny łańcuch z gniazda TLS. Certyfikat zaufania jest zapisany w `runtime/client` tej aplikacji, a klucze prywatne pozostają w `runtime/tls` na hoście. Po wymianie CA trzeba ponownie użyć kodu.

TOTP używa sekretu i bieżącego czasu, a nie wiadomości SMS lub e-mail. Telefon może generować kod offline; serwer także nie potrzebuje Internetu do jego sprawdzenia. Zegar demonstracyjnego naboru jest niezależny od rzeczywistego czasu używanego przez Authenticator. Oba urządzenia powinny mieć poprawnie ustawiony rzeczywisty czas. Wyłączenie TOTP wymaga hasła i aktualnego kodu, unieważnia pozostałe sesje. Podstawa mechanizmu: [RFC 6238](https://www.rfc-editor.org/rfc/rfc6238).

## Internet i kontenery — wybór

Powiadomienie w aplikacji zapisuje się w transakcji, która rejestruje zdarzenie. Jeśli odbiorca podał adres, a serwer ma włączony SMTP, w tej samej transakcji zapisuje się wpis kolejki pocztowej. Osobny wątek podejmuje wysyłkę, ponawia przejściowe niepowodzenia i sprawdza, czy adres nadal odpowiada preferencji kandydata. Klienci nie potrzebują dostępu do SMTP ani jego danych logowania. [Konfiguracja poczty](../README.md#włączanie-poczty).

| Wariant | Konfiguracja | Zastosowanie |
|---|---|---|
| Jeden laptop + wspólna LAN / Wi-Fi | Host, wykrywanie, kod przy pierwszym połączeniu | Prezentacja rekrutacji offline z danymi demo |
| Laptop + prywatny VPN między komputerami | Instalacja VPN na obu końcach, ręczny adres VPN, kod przy pierwszym połączeniu | Praca z różnych domów, np. [Tailscale](https://tailscale.com/docs/how-to/quickstart) |
| Publiczny VPS | Utrzymanie serwera, publiczny DNS/TLS, aktualizacje, kopie poza hostem, monitoring | Późniejsze trwałe wdrożenie |
| Kontenery API + PostgreSQL | Docker Compose, prywatna sieć między usługami, trwałe wolumeny, TLS na wejściu do API | Powtarzalne wdrożenie wspólnego serwera |

Przy wdrożeniu dla zespołu w Compose rozdziel API i bazę na dwie usługi. Daj osobne wolumeny bazie i prywatnym załącznikom oraz uruchamiaj migracje po sprawdzeniu gotowości bazy. PySide6 może korzystać z tego samego HTTPS jako aplikacja uruchamiana na komputerze uczestnika. [Dokumentacja Docker Compose](https://docs.docker.com/compose/).

Demonstracja używa zapisanych współrzędnych adresów. W nowym profilu przycisk ustalenia położenia wymaga od serwera połączenia z Geoportalem. Zewnętrzne materiały uczelni, podcast i plany zajęć otwierają się w przeglądarce.

Nie udostępniamy portu PostgreSQL w Internecie. Na obecnym etapie nie ma powodu wymagać Docker Desktop od użytkownika aplikacji. Prywatny VPN jest opcją wdrożenia, nie został zainstalowany ani skonfigurowany przez projekt. Po jego uruchomieniu serwer trzeba uruchomić ponownie, by certyfikat obejmował widoczny adres VPN. Publiczne przekierowanie portu routera nie jest domyślną konfiguracją.

Polecenie `python tools/e2e_smoke.py --https` uruchamia 12 oddzielnych klientów HTTPS na jednym komputerze. Sprawdza zaufanie certyfikatu, wspólny czas, odrzucenie spóźnionego zapisu i jedną publikację przy współbieżnym wywołaniu. Osobny odbiór obejmuje drugi komputer i sieć używaną podczas prezentacji.

## Portal webowy i tunel HTTPS bez ręcznych plików `.json` (v1.1)

Ten sam serwer Cheroot HTTPS (w trybie zespołowym) oraz Waitress (w trybie lokalnym) serwuje pod `/` responsywny **Portal Webowy** (`web/`) dla Gości, Kandydatów i Komisji (sesje w ciasteczku `HttpOnly; SameSite=Lax` z ochroną CSRF na istniejącej tabeli `admissions_session`; konta `admin` są na portalu webowym zablokowane). Z kolei okno logowania **aplikacji desktopowej** (`desktop/`) jest przeznaczone wyłącznie dla **Administratorów** (wysyła flagę `desktop_admin_only=True` i odrzuca logowanie kandydatów oraz komisji, kierując ich do portalu webowego).

- Z interfejsu desktopowego usunięto starsze przyciski ręcznego eksportu i importu plików `.json`. W sieci lokalnej offline desktop nadal korzysta z automatycznego wykrywania UDP oraz parowania 16-znakowym kodem z walidacją certyfikatu CA (N03, N05).
- Do wygodnego udostępniania bez hostingu administrator może w **Administracja → Portal webowy i połączenie zespołu** włączyć **Cloudflare Quick Tunnel** (`cloudflared tunnel --url https://127.0.0.1:<port> --no-tls-verify`) lub podać stały adres **Tailscale Funnel** (`https://*.ts.net`).
- Publiczny link HTTPS ma zaufany certyfikat SSL: przeglądarki kandydatów i komisji otwierają portal bez ostrzeżeń (również przez kod QR), a drugi komputer administratora w aplikacji desktopowej łączy się po wpisaniu samego linku `https://…` (bez kodu parowania i bez plików `.json`). PostgreSQL nadal nasłuchuje wyłącznie na `127.0.0.1`.
