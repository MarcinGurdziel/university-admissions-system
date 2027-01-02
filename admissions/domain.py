"""Czyste reguły liczenia punktów rekrutacyjnych i wyznaczania list zakwalifikowanych.

Plik zawiera serce matematyczne systemu Rekrutacja PK — jest całkowicie niezależny od bazy danych
i interfejsu, dzięki czemu dla tych samych danych zawsze daje identyczny, w pełni wyjaśnialny wynik.
Korzystają z niego usługi rekrutacyjne (`services.py`), walidacja ofert (`offers.py`) i przydział
akademików (`housing.py`) dla studiów I stopnia (wskaźnik WR), II stopnia (średnia) oraz podyplomowych.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re


_HIGHER_DIPLOMA_RE = re.compile(
    r'(?:^|[\s,;(/-])(?:'
    r'inżynier\w*|inzynier\w*|inż\.?|inz\.?|'
    r'licencjat\w*|lic\.?|'
    r'magister\w*|magistra|mgr\.?|'
    r'lekarz\w*|lek\.?|'
    r'doktor\w*|dr\.?|profesor\w*|prof\.?|'
    r'bachelor\w*|master\w*|engineer\w*|'
    r'b\.?\s?sc\.?|b\.?\s?eng\.?|m\.?\s?sc\.?|m\.?\s?eng\.?|b\.?\s?a\.?|m\.?\s?a\.?|ph\.?\s?d\.?|mba|llm'
    r')(?=$|[\s,;)/-])',
    re.IGNORECASE,
)
_NON_HIGHER_DIPLOMA_RE = re.compile(
    r'\b(?:technik\w*|matur\w*|liceum|liceal\w*|świadectw\w*|swiadectw\w*|średni\w*|sredni\w*|podstawow\w*|gimnazj\w*|dojrzałośc\w*|dojrzalosc\w*)\b',
    re.IGNORECASE,
)


def valid_higher_diploma_title(title):
    """Sprawdza, czy tytuł zawodowy oznacza ukończenie studiów wyższych co najmniej I stopnia (F10)."""
    text = ' '.join(str(title or '').split())
    if not text or len(text) > 120:
        return False
    if _NON_HIGHER_DIPLOMA_RE.search(text):
        return False
    return bool(_HIGHER_DIPLOMA_RE.search(text))


class RuleError(ValueError):
    """Błąd naruszenia reguły domenowej punktacji lub walidacji danych wejściowych."""
    pass


def number(value, minimum=0, maximum=100):
    """Konwertuje wartość na dokładny `Decimal` w zadanym przedziale z maksymalnie dwoma miejscami po przecinku."""
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise RuleError('Wpisz poprawną liczbę.')
    if not result.is_finite() or not Decimal(str(minimum)) <= result <= Decimal(str(maximum)):
        raise RuleError(f'Wartość musi należeć do zakresu {minimum}–{maximum}.')
    if result != result.quantize(Decimal('.01')):
        raise RuleError('Dopuszczalne są najwyżej dwa miejsca po przecinku.')
    return result


@dataclass(frozen=True)
class Result:
    """Niezmienny wynik obliczeń punktacji wraz ze słownikiem szczegółowego uzasadnienia dla kandydata."""
    score: Decimal | None
    explanation: dict


class AdmissionStrategy(ABC):
    """Wspólny interfejs strategii obliczania wyniku rekrutacyjnego dla wybranego stopnia studiów."""
    @abstractmethod
    def calculate(self, data: dict) -> Result:
        """Wylicza wynik punktowy i zwraca jego pełne wyjaśnienie na podstawie danych wejściowych."""
        raise NotImplementedError


class BachelorStrategy(AdmissionStrategy):
    """Punktacja studiów I stopnia wg wzoru WR = min(1000, 2×M + 6×P1 + 2×P2 + D)."""
    def calculate(self, data):
        """Oblicza wskaźnik WR z matematyki podstawowej, dwóch składników P1/P2, portfolio i premii."""
        m = number(data.get('M'))
        p1, p2 = number(data.get('P1')), number(data.get('P2', 0))
        # Zawsze przypisujemy wyższy wynik do mocniejszej wagi (6×P1), a niższy do słabszej (2×P2).
        if p2 > p1:
            p1, p2 = p2, p1
        # Wyróżniające portfolio podnosi słabszy składnik (P2) dopiero PO uporządkowaniu P1 >= P2.
        original_p2 = p2
        if data.get('excellent_portfolio'):
            p2 = Decimal(100)
        bonus = number(data.get('bonus_points', 50 if data.get('bonus_approved') else 0), 0, 50)
        if bonus != int(bonus):
            raise RuleError('Premia musi być całkowitą liczbą punktów od 0 do 50.')
        # Łączny wynik WR jest ograniczony górnym pułapem 1000 punktów.
        raw = 2 * m + 6 * p1 + 2 * p2 + bonus
        score = min(Decimal(1000), raw).quantize(Decimal('.01'))
        return Result(score, {'policy': 'WR ' + data.get('rule_version', '2027.2'), 'M': str(m), 'P1': str(p1), 'P2': str(p2),
                             'P2_before_portfolio': str(original_p2), 'D': str(bonus),
                             'uncapped': str(raw), 'score': str(score), 'cap': 1000,
                             'formula': 'min(1000, 2 × M + 6 × P1 + 2 × P2 + D)'})


class MasterStrategy(AdmissionStrategy):
    """Punktacja studiów II stopnia oparta wyłącznie na średniej ocen ze studiów I stopnia (2,00–5,00)."""
    def calculate(self, data):
        """Waliduje i zwraca średnią ocen kandydata jako wynik rekrutacyjny II stopnia."""
        score = number(data.get('average'), 2, 5)
        return Result(score, {'policy': 'Średnia I stopnia 2027.1', 'average': str(score), 'score': str(score)})


class PostgraduateStrategy(AdmissionStrategy):
    """Kwalifikacja na studia podyplomowe: wymaga dyplomu co najmniej I stopnia, bez punktacji (decyduje kolejność zgłoszeń)."""
    def calculate(self, data):
        """Sprawdza posiadanie dyplomu wyższego i zwraca uzasadnienie oparte na kolejności złożenia zgłoszenia."""
        if not valid_higher_diploma_title(data.get('diploma')):
            raise RuleError('Wymagany jest dyplom ukończenia co najmniej studiów I stopnia (np. inżynier, licencjat, magister).')
        return Result(None, {'policy': 'Kolejność kompletnych zgłoszeń 2027.1', 'submitted_at': data.get('submitted_at')})


STRATEGIES = {'I': BachelorStrategy(), 'II': MasterStrategy(), 'PG': PostgraduateStrategy()}


def select_with_ties(rows, capacity, degree):
    """Porządkuje kandydatów i wyznacza zakwalifikowanych, przyjmując wszystkich z wynikiem równym progowi (remisy)."""
    if degree == 'PG':
        ordered = sorted(rows, key=lambda r: (r[2], r[0]))
        return ordered, {r[0] for r in ordered[:max(0, capacity)]}
    ordered = sorted(rows, key=lambda r: (-r[1].score, r[0]))
    if capacity <= 0:
        return ordered, set()
    # Próg kwalifikacji wyznacza ostatnia osoba mieszcząca się w limicie miejsc; osoby z takim samym wynikiem też przechodzą.
    cutoff = ordered[min(capacity, len(ordered)) - 1][1].score if ordered else None
    return ordered, {r[0] for r in ordered if r[1].score >= cutoff}
