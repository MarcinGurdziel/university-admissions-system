"""Docelowe widoki powiadomień kandydata, również dla starszych wpisów."""
from django.urls import reverse

from admissions.campus import WELCOME_NOTIFICATION
from admissions.models import HousingApplication, Notification


APPLICATION_NOTICES = {
    'Zgłoszenie zostało złożone', 'Weryfikacja zgłoszenia', 'Opublikowano wyniki',
    'Termin potwierdzenia minął', 'Zainteresowanie ofertą poniżej minimum',
    'Zakończenie rekrutacji', WELCOME_NOTIFICATION, 'Witaj w społeczności akademickiej!',
}


def notice_link(notice, user):
    dest = Notification.Destination
    app = notice.target_application if notice.target_application_id else None
    if not app and not notice.destination and notice.title in APPLICATION_NOTICES:
        if notice.title == WELCOME_NOTIFICATION:
            program = notice.message.removeprefix('Gratulacje! Uruchomiono kierunek ').partition('. ')[0]
        else:
            program = notice.message.partition(': ')[0]
        matches = list(user.applications.filter(offer__program__name=program).select_related('offer')[:2])
        if len(matches) == 1:
            app = matches[0]
    if app and app.candidate_id == user.pk:
        anchor = '#slubowanie' if notice.title == WELCOME_NOTIFICATION else ''
        if notice.title == 'Witaj w społeczności akademickiej!':
            return reverse('web-student-card', args=[app.pk]), 'Otwórz legitymację'
        url = reverse('web-app-detail', args=[app.pk])
        return f'{url}?campaign_id={app.offer.campaign_id}{anchor}', ('Złóż ślubowanie' if anchor else 'Otwórz zgłoszenie')
    if notice.destination == dest.HOUSING or notice.title == 'Wynik wniosku o akademik':
        campaign_id = notice.target_campaign_id
        if not campaign_id and not notice.destination:
            campaigns = list(HousingApplication.objects.filter(candidate=user).values_list('campaign_id', flat=True)[:2])
            if len(campaigns) == 1:
                campaign_id = campaigns[0]
        url = reverse('web-candidate-housing')
        edition = f'?campaign_id={campaign_id}' if campaign_id else ''
        return f'{url}{edition}#wynik-akademika', 'Sprawdź wynik'
    if notice.destination == dest.SUPPORT:
        return reverse('web-faq') + '#rozmowa', 'Otwórz rozmowę'
    if notice.destination == dest.APPLICATION or notice.title in APPLICATION_NOTICES:
        return reverse('web-candidate-apps'), 'Zobacz zgłoszenia'
    return '', ''
