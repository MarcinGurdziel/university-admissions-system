# Instrukcja użytkownika

## Kandydat

Otwórz w przeglądarce adres portalu udostępniony przez administratora (lub zeskanuj kod QR — nie trzeba pobierać aplikacji desktopowej). Przed logowaniem możesz przeglądać kierunki, uczelnię, wykładowców, progi i Kraków. W trybie demonstracyjnym konta przykładowe są dostępne na ekranie logowania.

Utwórz konto, zapisz dane osobowe i adres, uzupełnij wyniki lub ukończone studia odpowiednio do stopnia. W „Moim profilu” dodaj zdjęcie oraz każdy potrzebny dokument przy jego własnym wierszu. Możesz podać oddzielny adres e-mail powiadomień; wysyłka działa po konfiguracji SMTP przez administratora.

Wybierz ofertę, utwórz zgłoszenie, dodaj jego dowód wpłaty i wyślij do komisji przed terminem. Profil dostarcza aktualne wersje dokumentów w chwili złożenia. Zmiana pliku w profilu nie przepisuje historii oceny.

Zwrot do uzupełnienia zawiera uzasadnienie. Popraw wskazane dane i ponownie wyślij w terminie. Po publikacji sprawdź wynik i potwierdź miejsce przed końcem tury. Czerwona kropka wskazuje nieodczytane powiadomienia. Zatwierdzone przyjęcie i uruchomienie kierunku udostępniają instrukcję ślubowania, materiały na początek studiów i podgląd legitymacji demonstracyjnej.

W akademikach zapisz preferowany dom i aktualny adres. Wynik po zakończeniu naboru uwzględnia przyjęcie na uruchomione studia, odległość i wynik rekrutacji zgodnie z zasadami opisanymi w README. Dane, opłaty i legitymacja mają charakter demonstracyjny.

## Komisja

Otwórz „Weryfikacja zgłoszeń”, wybierz rekord i sprawdź pliki, kwotę, osiągnięcia i zdjęcie. Zatwierdź, zwróć do uzupełnienia lub odrzuć z uzasadnieniem. W operacji zbiorczej przejrzyj powody pominięcia zgłoszeń.

W „Kierunki i listy” oraz „Ranking na żywo” wybierz ofertę i turę. Po zamknięciu zapisów opublikuj listę. Korekta tworzy nową wersję z uzasadnieniem; nie edytuje się poprzedniej publikacji. Oferty można konfigurować wyłącznie w dozwolonym okresie planowania.

Po zakończeniu naboru sprawdź minimum potwierdzonych miejsc, stan uruchomienia i eksport przyjętych. Aplikacja nie jest bankową bramką płatniczą i nie prowadzi ręcznego wpisywania dowolnej liczby punktów poza regułami naboru.

## Administrator

Korzystaj z aplikacji desktopowej (na komputerze serwera lub zdalnie przez „Połącz z serwerem w sieci” — w LAN z kodem parowania albo przez publiczny link HTTPS tunelu). Twórz oddzielne konta pracowników uczelni (Komisja / Administrator) oraz przełączaj role między rolami pracowniczymi (konta kandydatów nie mogą zostać przekształcone w konta pracowników), udostępniaj portal webowy (kod QR, tunel Cloudflare HTTPS), w razie utraty dostępu przez kandydata lub członka komisji wygeneruj nowy jednorazowy kod odzyskiwania lub awaryjnie wyłącz TOTP. Treści portalu oraz grafiki (zdjęcia banerów, miejsc w Krakowie, kierunków, slajdów pulpitu i portrety wykładowców) edytuj bezpośrednio na docelowych widokach (przyciski **Edytuj** na kartach kierunków, wykładowców, akademików i harmonogramu oraz **Tryb edycji** w sekcji **TREŚCI PORTALU**: „Odkryj PK”, „Życie na PK”, „Poznaj Kraków”), a karuzelę slajdów i linki uczelniane w centrum **Administracja → Treści i katalog**. Wybieraj demonstracyjne etapy czasu albo twórz nowy nabór. Zamknięta edycja zachowuje wyniki, dokumenty i historię. Kopie twórz przed aktualizacją oraz przed istotną zmianą danych.

Konfigurację serwera LAN i certyfikatów opisuje KLIENT-SERWER.md. Czynności właściciela PostgreSQL, migracje i odtwarzanie opisuje database/ADMINISTRACJA.md. Konto administratora aplikacji nie jest równoznaczne z bezpośrednim dostępem DBA.
