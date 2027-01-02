"""Katalog fikcyjnych sylwetek wykładowców prezentowanych kandydatom w przewodniku po uczelni.

Plik dostarcza domyślny, wbudowany zestaw opisów prowadzących dla wszystkich wydziałów PK
na potrzeby trybu demonstracyjnego oraz pracy bez połączenia z zewnętrznym systemem POL-on/RAD-on.
Jeśli administrator zmieni sylwetki w panelu redakcyjnym (`admissions/editorial.py`), funkcja
`catalog()` automatycznie zwróci zaktualizowaną wersję z CMS.

Żaden wpis nie reprezentuje rzeczywistego pracownika PK ani danych zaimportowanych z systemu POL-on.
"""
from .catalog_data import FACULTIES

# Adresy zewnętrznego repozytorium nauki RAD-on udostępniane w metadanych katalogu.
RADON_URL = 'https://radon.nauka.gov.pl/'
RADON_API_URL = 'https://radon.nauka.gov.pl/pomoc/knowledge-base/katalog-udostepnianych-danych-api/'

# Pola krotki: id, wydział, imię i nazwisko, hasło przewodnie, przedmiot, kierunek, semestr,
# opis, przykładowe zajęcia, tematy, typ i tytuł dorobku, wiadomość. Wszystkie dane są fikcyjne.
PROFILES = [
    ('lena','WIiM','dr inż. Lena Sadowska','Dane, które mają znaczenie','Bazy danych','Informatyka',3,
     'Bada, jak szybciej znajdować informacje w dużych zbiorach danych.',
     'Zaprojektujesz bazę dla rozkładów jazdy i zobaczysz w planie zapytania, co przyspiesza wyszukiwanie.',
     ['Indeksy','Jakość danych','Wyszukiwanie'],'Publikacja','Jak indeksy wpływają na wyszukiwanie połączeń',
     'Na pierwszych zajęciach liczy się ciekawość. Pytaj, gdy coś działa inaczej, niż się spodziewasz.'),
    ('michal','WIiM','dr Michał Jeleń','Najkrótsza droga do rozwiązania','Algorytmy i struktury danych','Informatyka',2,
     'Projektuje algorytmy do problemów związanych z transportem.',
     'Porównasz trasy kuriera i sprawdzisz, jak algorytm wybiera najkorzystniejszą z nich.',
     ['Grafy','Optymalizacja','Złożoność'],'Publikacja','Trasy w zmieniającej się sieci drogowej',
     'Zacznij od rozrysowania problemu. Dobry szkic często prowadzi do krótkiego programu.'),
    ('olga','WA','dr inż. arch. Olga Radecka','Przestrzeń pełna światła','Projektowanie architektoniczne','Architektura',3,
     'Szuka sposobów na przywracanie życia istniejącym budynkom.',
     'Zbudujesz makietę niewielkiego pawilonu i sprawdzisz, jak zmienia się w nim światło w ciągu dnia.',
     ['Światło','Adaptacja','Przestrzeń'],'Publikacja','Światło dzienne w niewielkich przestrzeniach publicznych',
     'Przynieś pierwsze szkice na konsultacje. Warto sprawdzić kilka pomysłów, zanim wybierzesz jeden.'),
    ('nela','WA','dr inż. Nela Zaleska','Miasto, które zatrzymuje wodę','Projektowanie zieleni','Architektura krajobrazu',4,
     'Projektuje zieleń pomagającą miastom radzić sobie z upałem i ulewami.',
     'Zaprojektujesz ogród deszczowy i oszacujesz, ile wody zatrzyma na działce.',
     ['Retencja','Zieleń','Mikroklimat'],'Patent — przykład','Moduł retencyjny do zieleni przyulicznej',
     'Po deszczu możesz zobaczyć w mieście coś, co przyda się na kolejnych zajęciach.'),
    ('adam','WIEiK','dr inż. Adam Wolski','Elektronika, która reaguje','Podstawy automatyki','Elektrotechnika i automatyka',3,
     'Łączy czujniki i sterowanie w układy reagujące na otoczenie.',
     'Uruchomisz czujnik i dostroisz regulator utrzymujący stałą temperaturę.',
     ['Czujniki','Sterowanie','Robotyka'],'Projekt badawczy — przykład','Energooszczędny układ sterowania stanowiskiem pomiarowym',
     'Pierwszy działający układ daje satysfakcję. Zaczniemy od małych, sprawdzalnych kroków.'),
    ('ewa','WILiT','dr inż. Ewa Orłowska','Konstrukcje, którym można zaufać','Mechanika budowli','Budownictwo',3,
     'Sprawdza, jak konstrukcje zachowują się pod obciążeniem.',
     'Zbudujesz model mostu i porównasz pomiar ugięcia z wynikiem własnych obliczeń.',
     ['Mosty','Obciążenia','Symulacja'],'Publikacja','Od modelu mostu do oceny pracy konstrukcji',
     'Warto dotknąć modelu i zobaczyć, jak pracuje. Wtedy równania nabierają znaczenia.'),
    ('filip','WIMiF','dr inż. Filip Mazur','Zajrzyj w głąb materiału','Nauka o materiałach','Inżynieria materiałowa',2,
     'Bada, jak struktura materiału wpływa na jego trwałość.',
     'Przygotujesz próbkę, obejrzysz jej strukturę i połączysz obraz z wynikiem pomiaru twardości.',
     ['Struktura','Mikroskopia','Trwałość'],'Publikacja','Struktura powierzchni a odporność na zużycie',
     'Dobry eksperyment zaczyna się od pytania. Na zajęciach będzie miejsce na Twoje pytania.'),
    ('iga','WIŚiE','dr inż. Iga Brzezińska','Energia bliżej natury','Odnawialne źródła energii','Energetyka',4,
     'Sprawdza, jak łączyć źródła energii i ograniczać straty.',
     'Dobierzesz małą instalację energetyczną i porównasz jej pracę w różnych warunkach pogodowych.',
     ['Energia','Bilans','Środowisko'],'Projekt badawczy — przykład','Bilans energii w budynku z odnawialnymi źródłami',
     'Nie musisz znać wszystkich odpowiedzi. Nauczysz się sprawdzać, które rozwiązanie ma sens.'),
    ('roza','WIiTCh','dr inż. Róża Lis','Pomysły, które zmieniają proces','Technologia chemiczna','Technologia chemiczna',3,
     'Szuka sposobów ograniczania zużycia surowców w procesach chemicznych.',
     'Zaprojektujesz prosty proces i porównasz ilość zużytej wody oraz odzyskanych składników.',
     ['Procesy','Odzysk','Kataliza'],'Publikacja','Odzysk składników w niewielkiej instalacji procesowej',
     'W laboratorium obserwacja jest równie ważna jak obliczenia. Będziemy łączyć jedno z drugim.'),
    ('tomasz','WM','dr inż. Tomasz Radecki','Od szkicu do prototypu','Projektowanie maszyn','Mechanika i budowa maszyn',3,
     'Tworzy i sprawdza prototypy mechanizmów wspomagających człowieka.',
     'Zamodelujesz mechanizm, przygotujesz prototyp i sprawdzisz jego ruch.',
     ['Mechanizmy','Prototypy','Druk 3D'],'Patent — przykład','Modułowy chwytak do stanowisk edukacyjnych',
     'Pomysł nie musi być od razu doskonały. Prototyp pomoże zobaczyć, co poprawić.'),
    ('karolina','WIiM','dr Karolina Mirska','Od danych do prognozy','Modelowanie matematyczne','Matematyka stosowana',4,
     'Przekłada zjawiska i pomiary na modele, które można sprawdzić.',
     'Na danych z licznika rowerów porównasz dwie prognozy ruchu i opiszesz ich niepewność.',
     ['Modele','Prognozowanie','Niepewność'],'Publikacja','Proste modele ruchu rowerowego w mieście',
     'Jeśli model się myli, zacznij od sprawdzenia założeń. Taki wynik też jest wartościowy.'),
    ('julia','WIEiK','dr inż. Julia Łęcka','Pomiar w małym urządzeniu','Systemy wbudowane','Informatyka w inżynierii komputerowej',4,
     'Projektuje urządzenia, które rejestrują pomiary przy małym zużyciu energii.',
     'Napiszesz prosty rejestrator temperatury i porównasz czas pracy przy dwóch częstotliwościach pomiaru.',
     ['Mikrokontrolery','Pomiary','Energia'],'Projekt badawczy — przykład','Autonomiczny rejestrator warunków w sali',
     'Dobry kod na urządzeniu zaczyna się od zrozumienia tego, co potrafi sprzęt.'),
    ('kamil','WILiT','dr inż. Kamil Leśny','Transport bez zatorów','Modelowanie ruchu','Transport i logistyka',4,
     'Bada zależność między organizacją skrzyżowania a czasem przejazdu.',
     'Porównasz dwie organizacje ruchu na modelu skrzyżowania i wyjaśnisz ich wpływ na oczekiwanie pieszych.',
     ['Ruch drogowy','Dostępność','Symulacja'],'Publikacja','Czas oczekiwania pieszych na skrzyżowaniach',
     'Gdy liczysz opóźnienia, pomyśl o każdej osobie korzystającej z ulicy.'),
    ('maja','WIMiF','dr Maja Wierna','Fizyka widoczna w świetle','Optyka','Fizyka techniczna',3,
     'Wykorzystuje obraz i widmo światła do pomiarów bez dotykania próbki.',
     'Zmierzysz widmo kilku źródeł światła i sprawdzisz, co zmienia się po użyciu filtra.',
     ['Optyka','Widma','Czujniki'],'Publikacja','Kalibracja kompaktowego stanowiska optycznego',
     'Najpierw obejrzyj wynik. Zanim przejdziesz do obliczeń, zapytaj, skąd biorą się różnice.'),
    ('antoni','WIŚiE','dr inż. Antoni Cedro','Woda pod dobrą kontrolą','Sieci wodociągowe','Inżynieria środowiska',4,
     'Analizuje przepływ i straty wody w sieciach miejskich.',
     'Sprawdzisz na modelu osiedla, które odcinki sieci wymagają pomiaru ciśnienia.',
     ['Hydraulika','Sieci','Retencja'],'Projekt badawczy — przykład','Wskaźniki strat w sieci wodociągowej',
     'Najlepszy pomiar to taki, który pomaga podjąć decyzję. Ustalimy, czego naprawdę potrzebujemy.'),
    ('pola','WIiTCh','dr inż. Pola Kwiecień','Materiały z myślą o obiegu','Analiza cyklu życia','Technologia chemiczna',5,
     'Porównuje obciążenia środowiskowe na kolejnych etapach życia produktu.',
     'Porównasz dwa warianty opakowania przy jednakowym zadaniu i uzasadnisz granicę analizy.',
     ['Cykl życia','Recykling','Surowce'],'Publikacja','Bilans materiałowy opakowań wielokrotnego użytku',
     'Zanim porównasz dwa wyniki, upewnij się, że oba odpowiadają na to samo pytanie.'),
    ('marta','WM','dr inż. Marta Wilga','Obliczenia przed prototypem','Modelowanie komputerowe','Informatyka stosowana',3,
     'Sprawdza, kiedy wynik symulacji wystarcza do podjęcia decyzji projektowej.',
     'W modelu wspornika zmienisz geometrię i porównasz przewidywane ugięcie z pomiarem.',
     ['Symulacja','Obliczenia','Weryfikacja'],'Publikacja','Granice uproszczeń w modelowaniu wsporników',
     'Ładny wykres to początek. Napisz, co sprawdziłeś i gdzie Twój model może się mylić.'),
    ('piotr','WM','dr inż. Piotr Jaruga','Dźwięk pracy maszyny','Diagnostyka maszyn','Mechanika i budowa maszyn',5,
     'Rozpoznaje stan mechanizmu na podstawie drgań i dźwięku.',
     'Zarejestrujesz drgania stanowiska i porównasz widmo dla dwóch prędkości obrotowych.',
     ['Drgania','Sygnały','Diagnostyka'],'Projekt badawczy — przykład','Pomiary drgań na stanowisku dydaktycznym',
     'Przy pomiarach przydają się cierpliwość i porządek. Zapisuj warunki każdej próby.'),
]


def default_catalog():
    """Buduje domyślny katalog ilustracyjnych sylwetek wykładowców bez korzystania z bazy danych."""
    people = []
    for index, row in enumerate(PROFILES):
        ident, faculty, name, focus, course, program, semester, bio, exercise, themes, kind, work, quote = row
        people.append(dict(
            id=ident, faculty=faculty, name=name, focus=focus, course=course, program=program,
            degree='I', semester=semester, bio=bio, exercise=exercise, themes=list(themes),
            works=[{'kind': kind, 'title': work, 'illustrative': True}], quote=quote, avatar=index,
            illustrative=True, external_person_id=None,
        ))
    return {
        'illustrative': True,
        'faculties': [{'code': c, 'name': n, 'color': a} for c, n, a in FACULTIES],
        'people': people,
        'repository': {
            'name': 'RAD-on / POL-on', 'url': RADON_URL, 'api_documentation': RADON_API_URL,
            'synchronized': False,
        },
    }


def catalog():
    """Zwraca listę wykładowców widoczną dla kandydata (z uwzględnieniem zmian z CMS lub wersję domyślną)."""
    try:
        from django.conf import settings
        if settings.configured:
            from .editorial import get_lecturers
            return get_lecturers()
    except Exception:
        # Gdy moduł jest importowany poza uruchomionym serwerem Django (np. w kliencie offline), zwracamy bazę domyślną.
        pass
    return default_catalog()
