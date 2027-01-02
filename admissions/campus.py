"""Publiczne dane informacyjne o kampusie PK, akademikach oraz linkach startowych dla studentów.

Plik stanowi wspólny słownik adresów domów studenckich (DS1–DS4), planów zajęć wydziałów,
mediów uczelnianych i komunikatów powitalnych wysyłanych po przyjęciu na studia. Jest używany
zarówno przez serwer (m.in. `services.py`, `editorial.py`), jak i przez aplikację desktopową.
"""

# Bazowy wykaz domów studenckich PK: (kod, nazwa, adres, opis, liczba miejsc, szerokość, długość WGS-84).
DORMS = (
    ('DS1', 'Rumcajs', 'Skarżyńskiego 3', 'Pokoje jedno- i dwuosobowe. Dom otaczają tereny zielone osiedla.', 450, '50.084792', '19.996731'),
    ('DS2', 'Leon', 'Skarżyńskiego 5', 'Standard Comfort, pokoje jedno- i dwuosobowe. W budynku działa administracja osiedla.', 420, '50.085446', '19.997005'),
    ('DS3', 'Bartek', 'Skarżyńskiego 7', 'Pokoje dwu- i trzyosobowe. Na osiedlu są miejsca do nauki i rekreacji.', 530, '50.085993', '19.997235'),
    ('DS4', 'Balon', 'Skarżyńskiego 9', 'Pokoje dwuosobowe. Budynek ma windę i dostosowane składy mieszkalne.', 400, '50.086510', '19.996604'),
)
# Domyślne linki do serwisów studenckich oraz treść powitalna po uruchomieniu kierunku.
HOUSING_URL = 'https://akademiki.pk.edu.pl/'
HOUSING_FEES = 'https://akademiki.pk.edu.pl/cennik/'
HOUSING_MAP = 'https://pk.edu.pl/politechnika/o-uczelni/nasze-kampusy/osiedle-studenckie/'
ADAPCIAK = 'https://rekrutacja.pk.edu.pl/mocne-strony-pk/poznajmy-sie/'
ACCOUNTS = 'https://cc.pk.edu.pl/aktywacja-konta-studenci/'
DELTA = 'https://delta.pk.edu.pl/'
WELCOME_NOTIFICATION = 'Witaj na Politechnice'
WELCOME_OATH_INSTRUCTION = (
    'Jeśli ślubowanie jest jeszcze przed Tobą, otwórz zgłoszenie na ten kierunek w zakładce '
    '„Moje zgłoszenia” i wybierz „Złóż ślubowanie”.'
)
# Oficjalne strony z planami zajęć dla poszczególnych wydziałów PK.
DEPARTMENT_PLANS = {
    'WA': 'https://arch.pk.edu.pl/dziekanat/plan-zajec/',
    'WIiM': 'https://it.pk.edu.pl/studenci/na-studiach/rozklady-zajec/',
    'WIEiK': 'https://plany.wieik.pk.edu.pl/doku.php?id=start:plany',
    'WILiT': 'https://wilit.pk.edu.pl/dla-studenta/organizacja-zajec/',
    'WIMiF': 'https://imf.pk.edu.pl/studenci/na-studiach/rozklady-zajec/',
    'WIŚiE': 'https://wisie.pk.edu.pl/dla-studenta/plany-zajec/',
    'WIiTCh': 'https://chemia.pk.edu.pl/studenci/harmonogram-zajec/',
    'WM': 'https://mech.pk.edu.pl/studenci/rozklad-zajec/',
}
# Kanały komunikacji, samorząd i media Politechniki Krakowskiej.
SCHEDULES = 'https://samorzad.pk.edu.pl/student/'
PODCAST = 'https://www.youtube.com/watch?v=rEQtIx4ZLyo'
PODCAST_SPOTIFY = 'https://open.spotify.com/show/4j3RI8DyCbMM30vLAvUleg'
FACEBOOK = 'https://www.facebook.com/Politechnika.Krakowska'
INSTAGRAM = 'https://www.instagram.com/politechnika_krakowska/'
PK_MEDIA = 'https://www.pk.edu.pl/index.php?Itemid=1502&id=4053&lang=pl&option=com_content&view=article'
RADIO = 'https://www.pk.edu.pl/index.php?Itemid=1156&id=2612&lang=pl&option=com_content&view=article'
