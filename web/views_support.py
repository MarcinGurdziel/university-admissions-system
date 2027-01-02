"""Strona najczęściej zadawanych pytań (FAQ) oraz dwustronna rozmowa kandydata z komisją.

Udostępnia bazę podpowiedzi o przebiegu rekrutacji dla wszystkich odwiedzających,
a zalogowanym kandydatom i członkom komisji zapewnia czat wsparcia aktualizowany
automatycznie w tle przez HTMX. Korzysta z logiki zapisu i powiadomień w ``admissions.support``.
"""
from django.db.models import Max, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from admissions import support
from admissions.models import User
from .auth import web_view
from .helpers import error_text


# Stały zestaw pytań i odpowiedzi wyświetlany w sekcji „FAQ i kontakt”.
FAQ = (
    ('Zgłoszenie i dokumenty', (
        ('Jak rozpocząć zgłoszenie?',
         'Wybierz kierunek i tryb studiów w katalogu. Utwórz szkic, uzupełnij profil i wymagane dokumenty, '
         'a potem złóż zgłoszenie przed końcem zapisów.', 'Kierunki studiów', '/kierunki'),
        ('Gdzie dodać świadectwo, dyplom i potwierdzenie wpłaty?',
         'Świadectwo lub dyplom dodaj w „Moim profilu”. Potwierdzenie przelewu dodaj w szczegółach wybranego zgłoszenia. '
         'Złożone zgłoszenie zachowuje wersje dokumentów z chwili wysłania.', '', ''),
        ('Jak komisja sprawdza opłatę?',
         'Komisja porównuje kwotę na potwierdzeniu przelewu z opłatą wskazaną w ofercie. '
         'Dane do przelewu są w szczegółach szkicu zgłoszenia.', '', ''),
        ('Co zrobić, gdy zgłoszenie wróci do uzupełnienia?',
         'Otwórz zgłoszenie i przeczytaj wiadomość komisji. Popraw dane lub załączniki, '
         'a następnie złóż zgłoszenie ponownie w trakcie zapisów.', '', ''),
    )),
    ('Wyniki i przyjęcie', (
        ('Co decyduje o kolejności na liście?',
         'Na I stopniu system wylicza wynik z przedmiotów uwzględnianych przez dany kierunek. '
         'Na II stopniu liczy się średnia ocen z poprzednich studiów. Na studiach podyplomowych '
         'decyduje kolejność złożenia kompletnych zgłoszeń.', '', ''),
        ('Kiedy sprawdzę wynik rekrutacji?',
         'Komisja publikuje listę po zakończeniu zapisów i rozpatrzeniu zgłoszeń. '
         'Wynik znajdziesz w szczegółach zgłoszenia, a o publikacji poinformuje Cię aplikacja.',
         'Harmonogram', '/harmonogram'),
        ('Co zrobić po zakwalifikowaniu?',
         'Potwierdź miejsce w szczegółach zgłoszenia przed końcem tury. '
         'Po uruchomieniu kierunku aplikacja przekaże przyjętym na studia I i II stopnia informację o ślubowaniu.', '', ''),
    )),
    ('Akademiki i konto', (
        ('Jak złożyć wniosek o akademik?',
         'Złóż zgłoszenie na studia I lub II stopnia i uzupełnij położenie adresu zamieszkania w profilu. '
         'W zakładce „Akademiki” wybierz preferowany dom i złóż wniosek przed końcem naboru.', '', ''),
        ('Kiedy poznam wynik wniosku o akademik?',
         'Przydział miejsc odbywa się przy zamknięciu edycji rekrutacji, po ostatniej turze. '
         'Wynik pojawi się w zakładce „Akademiki” oraz w powiadomieniach.', '', ''),
        ('Jak odzyskać dostęp do konta?',
         'Jeśli masz kod odzyskiwania, możesz użyć go do ustawienia nowego hasła. '
         'Pomoc przy utracie kodu uzyskasz od administratora systemu.', 'Odzyskaj dostęp', '/odzyskiwanie'),
    )),
)


def _thread(candidate, url):
    messages = list(candidate.support_thread.order_by('-pk')[:80])
    return {
        'messages': list(reversed(messages)), 'latest': messages[0].pk if messages else 0,
        'thread_url': url, 'chat_available': candidate.is_active, 'candidate': candidate,
    }


def _send(request, candidate, page):
    try:
        support.send_message(request.web_user, candidate.pk, request.POST.get('message', ''))
    except Exception as exc:
        return {'chat_error': error_text(exc), 'draft': request.POST.get('message', '')[:2000]}
    return redirect(page + '#rozmowa')


@web_view()
@never_cache
@require_http_methods(['GET', 'POST'])
def faq_view(request):
    """Wyświetla stronę FAQ, a dla zalogowanego kandydata również okno rozmowy z komisją."""
    user = request.web_user
    chat = {}
    if user and user.role == User.Role.CANDIDATE:
        if request.method == 'POST':
            sent = _send(request, user, reverse('web-faq'))
            if not isinstance(sent, dict):
                return sent
            chat.update(sent)
        chat.update(_thread(user, reverse('web-candidate-thread')))
    elif request.method == 'POST':
        return HttpResponse(status=403)
    return render(request, 'web/faq.html', {'active_nav': 'faq', 'faq': FAQ, **chat})


@web_view(roles=('candidate',))
@never_cache
@require_GET
def candidate_thread(request):
    """Zwraca zaktualizowany fragment wiadomości kandydata dla cyklicznego odpytywania HTMX."""
    return _thread_response(request, request.web_user, reverse('web-candidate-thread'))


def _thread_response(request, candidate, url):
    latest = candidate.support_thread.aggregate(latest=Max('pk'))['latest'] or 0
    # Brak nowych wiadomości od ostatniego zapytania — zwracamy 204, aby HTMX nie przeładowywał listy.
    if request.GET.get('since') == str(latest):
        return HttpResponse(status=204)
    return render(request, 'web/partials/support_messages.html', _thread(candidate, url))


def _threads(query):
    rows = User.objects.filter(role=User.Role.CANDIDATE, support_thread__isnull=False)
    if query:
        rows = rows.filter(Q(first_name__icontains=query) | Q(last_name__icontains=query) | Q(email__icontains=query))
    rows = list(rows.annotate(latest_message=Max('support_thread__pk')).order_by('-latest_message')[:60])
    # Sygnatura stanu listy pozwala wykryć nową wiadomość lub zmianę aktywności konta bez pełnego odświeżania.
    revision = ','.join(f'{u.latest_message}:{int(u.is_active)}' for u in rows)
    return {'threads': rows, 'thread_revision': revision, 'q': query}


@web_view(roles=('commission',))
@never_cache
@require_http_methods(['GET', 'POST'])
def commission_support(request, candidate_id=None):
    """Panel rozmów komisji z kandydatami umożliwiający przegląd wątków i wysyłanie odpowiedzi."""
    query = request.GET.get('q', '').strip()[:150]
    ctx = {'active_nav': 'commission_support', 'selected_id': '', **_threads(query)}
    if candidate_id is not None:
        candidate = get_object_or_404(User, pk=candidate_id, role=User.Role.CANDIDATE)
        if not candidate.support_thread.exists():
            return HttpResponse(status=404)
        if request.method == 'POST':
            sent = _send(request, candidate, reverse('web-commission-support-thread', args=[candidate.pk]))
            if not isinstance(sent, dict):
                return sent
            ctx.update(sent)
        ctx.update(_thread(candidate, reverse('web-commission-support-messages', args=[candidate.pk])))
    elif request.method == 'POST':
        return HttpResponse(status=405)
    return render(request, 'web/commission/support.html', ctx)


@web_view(roles=('commission',))
@never_cache
@require_GET
def commission_threads(request):
    """Odświeża w tle boczną listę wątków komisji (zwraca 204, gdy od ostatniego sprawdzenia nic się nie zmieniło)."""
    ctx = _threads(request.GET.get('q', '').strip()[:150])
    ctx['selected_id'] = request.GET.get('selected', '')
    if request.GET.get('rev') == ctx['thread_revision']:
        return HttpResponse(status=204)
    return render(request, 'web/commission/partials/support_threads.html', ctx)


@web_view(roles=('commission',))
@never_cache
@require_GET
def commission_messages(request, candidate_id):
    """Odświeża w tle listę wiadomości w wybranym wątku kandydata w panelu komisji."""
    candidate = get_object_or_404(User, pk=candidate_id, role=User.Role.CANDIDATE)
    return _thread_response(request, candidate, reverse('web-commission-support-messages', args=[candidate_id]))
