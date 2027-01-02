"""Przykładowe stawki czesnego semestralnego używane przy generowaniu ofert demonstracyjnych.

Plik przechowuje orientacyjne kwoty opłat za semestr dla studiów niestacjonarnych (I i II stopnia)
oraz studiów podyplomowych na poszczególnych wydziałach PK. Korzystają z niego migracje danych oraz
polecenie zasilające bazę (`seed_demo.py`); studia stacjonarne pozostają bezpłatne.
"""

# Czesne semestralne (PLN) na studiach niestacjonarnych: krotka (I stopień, II stopień) wg kodu wydziału.
PART_TIME = {'WA': (4200, 4500), 'WIiM': (3200, 3500), 'WIEiK': (3300, 3700),
             'WILiT': (3400, 3800), 'WIMiF': (3200, 3600), 'WIŚiE': (3200, 3500),
             'WIiTCh': (3300, 3700), 'WM': (3400, 3800)}

# Czesne semestralne (PLN) na studiach podyplomowych wg kodu wydziału.
POSTGRADUATE = {'WA': 3600, 'WIiM': 3100, 'WIEiK': 3900, 'WILiT': 2800, 'WIMiF': 4200,
                'WIŚiE': 2600, 'WIiTCh': 2900, 'WM': 3300}


def demo_tuition(faculty, degree, mode):
    """Zwraca orientacyjne czesne semestralne dla studiów płatnych albo `None` dla bezpłatnych stacjonarnych."""
    if degree == 'PG':
        return POSTGRADUATE.get(faculty, 3000)
    return PART_TIME.get(faculty, (3200, 3600))[degree == 'II'] if mode == 'N' else None
