"""Kompleksowe testy integracyjne i E2E portalu webowego (Gość, Kandydat, Komisja) oraz administracyjnego API ratunkowego."""
from decimal import Decimal
import gzip
from io import BytesIO
from unittest.mock import patch
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from PIL import Image
import pyotp
from reportlab.pdfgen import canvas as pdf_canvas
from rest_framework.test import APIClient

from admissions import api as api_views, profiles, services
from admissions.identity import demo_pesel
from admissions.models import (
    AllowedProfession, Application, AuditEvent, Campaign, CandidateContact, CandidateIdentity,
    Diploma, Document, ExamResult, HousingApplication, Notification, Offer, ProfileDocument,
    ProfilePhoto, Publication, Residence, Session, SupportMessage, User,
)
from web.auth import COOKIE_NAME


def _png_bytes(width=240, height=240, color=(20, 60, 120)):
    buf = BytesIO()
    Image.new('RGB', (width, height), color=color).save(buf, format='PNG')
    return buf.getvalue()


def _pdf_bytes(text='Dokument testowy'):
    buf = BytesIO()
    c = pdf_canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.save()
    return buf.getvalue()


class WebPortalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.demo_pw = 'TestPortalPass123!'
        call_command('seed_demo', password=cls.demo_pw, verbosity=0)

    def _web_login(self, email, password=None, code=''):
        client = Client(enforce_csrf_checks=False)
        resp = client.post('/logowanie', {'email': email, 'password': password or self.demo_pw, 'code': code})
        return client, resp

    def _api_admin(self):
        client = APIClient()
        res = client.post('/api/login', {'email': 'admin@demo.local', 'password': self.demo_pw}, format='json')
        self.assertEqual(res.status_code, 200)
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + res.json()['token'])
        return client

    def test_guest_pages_and_htmx_filters(self):
        client = Client()
        for url in ('/odkryj', '/kierunki', '/zycie-na-pk', '/wykladowcy', '/krakow', '/progi'):
            resp = client.get(url)
            self.assertEqual(resp.status_code, 200, url)
        partial = client.get('/kierunki?q=Informatyka', HTTP_HX_REQUEST='true')
        self.assertEqual(partial.status_code, 200)
        self.assertContains(partial, 'Informatyka')
        self.assertNotContains(partial, '<!DOCTYPE html>')
        thresh_partial = client.get('/progi?degree=II&mode=S', HTTP_HX_REQUEST='true')
        self.assertEqual(thresh_partial.status_code, 200)
        self.assertNotContains(thresh_partial, '<!DOCTYPE html>')

    def test_csrf_enforced_on_web_post(self):
        client = Client(enforce_csrf_checks=True)
        resp = client.post('/logowanie', {'email': 'kandydat@demo.local', 'password': self.demo_pw})
        self.assertEqual(resp.status_code, 403)

    def test_theme_follows_the_account_across_logins(self):
        candidate, _ = self._web_login('kandydat@demo.local')
        self.assertContains(candidate.get('/profil'), 'data-theme="light"')
        response = candidate.post('/wyglad', {'theme': 'dark'}, HTTP_ACCEPT='application/json')
        self.assertEqual(response.json(), {'theme': 'dark'})
        self.assertEqual(candidate.post('/wyglad', {'theme': 'sepia'}, HTTP_ACCEPT='application/json').status_code, 400)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.cookies.update(candidate.cookies)
        self.assertEqual(csrf_client.post('/wyglad', {'theme': 'light'}).status_code, 403)
        self.assertEqual(candidate.get('/wyglad').status_code, 405)

        candidate.post('/wyloguj')
        candidate, _ = self._web_login('kandydat@demo.local')
        commission, _ = self._web_login('komisja@demo.local')
        self.assertContains(candidate.get('/profil'), 'data-theme="dark"')
        self.assertContains(commission.get('/komisja/pulpit'), 'data-theme="light"')
        self.assertContains(Client().get('/odkryj'), 'data-theme="light"')
        response = candidate.post('/wyglad', {'theme': 'light', 'next': '/profil'})
        self.assertRedirects(response, '/profil')
        self.assertContains(candidate.get('/profil'), 'data-theme="light"')

    def test_desktop_theme_is_exposed_at_next_sign_in(self):
        admin = self._api_admin()
        self.assertEqual(admin.get('/api/workspace').json()['user']['theme'], 'light')
        response = admin.post('/api/action', {'action': 'set_theme', 'theme': 'dark'}, format='json')
        self.assertEqual(response.json(), {'theme': 'dark'})
        response = APIClient().post('/api/login', {
            'email': 'admin@demo.local', 'password': self.demo_pw,
        }, format='json')
        self.assertEqual(response.json()['user']['theme'], 'dark')

    def test_workspace_session_view_returns_account_and_sync_state(self):
        admin = self._api_admin()
        response = admin.get('/api/workspace?view=session')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {'user', 'revision', 'unread_notifications'})
        self.assertEqual(response.json()['user']['email'], 'admin@demo.local')

    def test_public_stylesheet_can_be_compressed_and_revalidated(self):
        path = '/static/web/css/app.css'
        plain = self.client.get(path, HTTP_ACCEPT_ENCODING='identity')
        compressed = self.client.get(path, HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(compressed.status_code, 200)
        self.assertEqual(compressed['Content-Encoding'], 'gzip')
        self.assertIn('Accept-Encoding', compressed['Vary'])
        self.assertEqual(gzip.decompress(b''.join(compressed.streaming_content)), b''.join(plain.streaming_content))
        revalidated = self.client.get(path, HTTP_ACCEPT_ENCODING='gzip', HTTP_IF_NONE_MATCH=compressed['ETag'])
        self.assertEqual(revalidated.status_code, 304)
        self.assertEqual(revalidated['ETag'], compressed['ETag'])
        self.assertIn('public', revalidated['Cache-Control'])

    def test_support_is_private_and_replies_link_to_the_thread(self):
        cand, _ = self._web_login('kandydat@demo.local')
        other, _ = self._web_login('przyjety@demo.local')
        comm, _ = self._web_login('komisja@demo.local')
        account = User.objects.get(email='kandydat@demo.local')
        thread = f'/komisja/rozmowy/{account.pk}'

        self.assertContains(Client().get('/faq'), 'Najczęstsze pytania')
        self.assertEqual(cand.post('/faq', {'message': 'Kiedy będą wyniki?'}).status_code, 302)
        first = SupportMessage.objects.get(candidate=account)
        self.assertNotContains(other.get('/faq/wiadomosci'), first.body)
        self.assertEqual(other.get(thread).status_code, 403)
        self.assertContains(comm.get('/komisja/rozmowy'), thread)
        self.assertContains(comm.get(thread), first.body)
        self.assertEqual(cand.get(f'/faq/wiadomosci?since={first.pk}').status_code, 204)

        self.assertEqual(comm.post(thread, {'message': 'Zobacz daty w harmonogramie.'}).status_code, 302)
        self.assertContains(cand.get(f'/faq/wiadomosci?since={first.pk}'), 'Zobacz daty w harmonogramie.')
        self.assertContains(cand.get('/powiadomienia'), '/faq#rozmowa')

    def test_change_password_and_blocking_revoke_sessions(self):
        cand, _ = self._web_login('kandydat@demo.local')
        second, _ = self._web_login('kandydat@demo.local')
        new_password = 'HasloZmienioneTest42!'
        response = cand.post('/bezpieczenstwo', {
            'op': 'change_password', 'current_password': self.demo_pw,
            'new_password': new_password, 'confirmation': new_password,
        }, follow=True)
        self.assertContains(response, 'Hasło zmienione')
        self.assertEqual(second.get('/pulpit').status_code, 302)
        self.assertEqual(self._web_login('kandydat@demo.local')[1].status_code, 200)
        self.assertEqual(self._web_login('kandydat@demo.local', new_password)[1].status_code, 302)

        account = User.objects.get(email='kandydat@demo.local')
        offer = Offer.objects.filter(campaign=services.current_campaign(), degree='I').exclude(applications__candidate=account).first()
        draft = services.create_application(account, offer.pk)
        admin = self._api_admin()
        response = admin.post('/api/action', {
            'action': 'admin_block_account', 'user_id': account.pk, 'id': draft.pk, 'reason': 'Weryfikacja moderacji',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['result'], 'deleted')
        self.assertFalse(Application.objects.filter(pk=draft.pk).exists())
        self.assertFalse(Session.objects.filter(user=account).exists())
        self.assertEqual(cand.get('/pulpit').status_code, 302)
        self.assertEqual(self._web_login('kandydat@demo.local', new_password)[1].status_code, 200)

    def test_postal_suggestion_preserves_the_pending_profile(self):
        cand, _ = self._web_login('kandydat@demo.local')
        account = User.objects.get(email='kandydat@demo.local')
        payload = {
            'op': 'save', 'first_name': 'Anna', 'last_name': 'Nowe nazwisko', 'phone': '500600700',
            'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '2', 'postal_code': '35-064',
            'average': '4.30', 'exam_level': ['basic'], 'exam_subject': ['matematyka'], 'exam_value': ['75'],
        }
        with patch.object(profiles, 'geocode', side_effect=profiles.PostalCodeMismatch('31-155')):
            suggested = cand.post('/profil', payload)
        self.assertContains(suggested, 'Geoportal rozpoznał ten budynek')
        self.assertEqual(suggested.context['profile']['address']['street'], 'Warszawska')
        self.assertEqual(suggested.context['profile']['last_name'], 'Nowe nazwisko')
        self.assertEqual(suggested.context['exams_json'][0]['value'], '75')
        with patch.object(profiles, 'geocode', return_value=(Decimal('50.07'), Decimal('19.94'))):
            saved = cand.post('/profil', dict(payload, postal_code='31-155'))
        self.assertEqual(saved.status_code, 302)
        residence = Residence.objects.get(user=account)
        self.assertEqual((residence.city, residence.street, residence.postal_code), ('Kraków', 'Warszawska', '31-155'))

    def test_related_offers_use_shared_qualifications_without_a_candidate_exam(self):
        cand, _ = self._web_login('kandydat@demo.local')
        account = User.objects.get(email='kandydat@demo.local')
        campaign = services.current_campaign()
        offers = Offer.objects.filter(campaign=campaign, degree='I', state='open', mode='S').exclude(applications__candidate=account)
        source, peer = list(offers.order_by('pk')[:2])
        tech = 'technik kwalifikacja testowa'
        source.allowed_professions.all().delete()
        AllowedProfession.objects.bulk_create([
            AllowedProfession(offer=source, name=tech), AllowedProfession(offer=peer, name=tech),
        ])
        app = services.create_application(account, source.pk)
        path = f'/zgloszenia/{app.pk}'
        self.assertContains(cand.get(path), 'Pokrewne kierunki')
        app.status = 'rejected'
        app.save(update_fields=['status'])
        response = cand.get(path)
        self.assertContains(response, 'Co możesz teraz zrobić?')
        self.assertFalse(response.context['can_continue'])
        self.assertEqual(response.context['next_round'].number, 2)
        self.assertEqual([(o['id'], o['shared']) for o in response.context['alternatives']], [(peer.pk, [tech])])
        self.assertContains(cand.get('/zgloszenia'), path + '#co-dalej')
        self.assertContains(cand.get(f'/kierunki/{source.pk}'), f'/kierunki/{peer.pk}')
        self.assertEqual([o['id'] for o in self.client.get(f'/api/catalog/{source.pk}/related').json()], [peer.pk])
        self.assertFalse(account.exam_results.filter(subject=tech).exists())
        services.create_application(account, peer.pk)
        self.assertNotIn(peer.pk, [o['id'] for o in cand.get(path).context['alternatives']])

    def test_application_after_rejection_previews_and_submits_latest_profile_results(self):
        account = User.objects.get(email='kandydat@demo.local')
        commission = User.objects.get(email='komisja@demo.local')
        campaign = services.current_campaign()
        offers = campaign.offers.filter(degree='I', mode='S', state='open', portfolio_required=False,
                                         allowed_subjects__subject='informatyka').exclude(applications__candidate=account)
        first, second = list(offers.order_by('pk')[:2])

        def set_results(math, extended):
            account.exam_results.all().delete()
            ExamResult.objects.bulk_create([
                ExamResult(user=account, subject='matematyka', level='basic', value=math),
                ExamResult(user=account, subject='informatyka', level='extended', value=extended),
            ])

        def submit_offer(offer):
            app = services.create_application(account, offer.pk)
            Document.objects.create(application=app, kind='fee', revision=1, file='test.pdf',
                                    original_name='test.pdf', sha256='0' * 64)
            return services.submit(account, app.pk)

        set_results(91, 83)
        old = submit_offer(first)
        set_results(72, 64)
        other = submit_offer(second)
        self.assertEqual((other.input_snapshot['M'], other.input_snapshot['P1']), ('72.00', '64.00'))
        services.review(commission, old.pk, {'decision': 'reject', 'feedback': 'Proszę poprawić dokument.'})

        candidate, _ = self._web_login(account.email)
        url = f'/zgloszenia/{old.pk}'
        rejected = candidate.get(url)
        self.assertEqual(rejected.context['app']['preview']['M'], '91.00')
        self.assertNotContains(rejected, 'Otwórz szkic w turze')
        round2 = campaign.rounds.get(degree='I', number=2)
        campaign.demo_clock = round2.start
        campaign.save(update_fields=['demo_clock'])
        self.assertContains(candidate.get(url), 'Otwórz szkic w turze 2')
        draft = candidate.post(url, {'op': 'continue'}, follow=True)
        self.assertContains(draft, 'Podgląd z aktualnych danych w profilu')
        self.assertEqual((draft.context['app']['preview']['M'], draft.context['app']['preview']['P1']), ('72.00', '64.00'))
        self.assertIsNone(draft.context['app']['submitted_at'])

        account.exam_results.filter(level='extended').delete()
        incomplete = candidate.get(url)
        self.assertIsNone(incomplete.context['app']['preview'])
        self.assertContains(incomplete, 'Dodaj co najmniej jeden dopuszczony przedmiot')
        set_results(74, 69)
        self.assertRedirects(candidate.post(url, {'op': 'submit', 'expected_round': '2'}), url, fetch_redirect_response=False)
        old.refresh_from_db()
        self.assertEqual((old.status, old.round.number), ('submitted', 2))
        self.assertEqual((old.input_snapshot['M'], old.input_snapshot['P1']), ('74.00', '69.00'))

    def test_admin_blocked_from_web_portal(self):
        client, resp = self._web_login('admin@demo.local')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(COOKIE_NAME, client.cookies)
        self.assertContains(resp, 'wyłącznie w aplikacji desktopowej')

    def test_desktop_admin_only_login_blocks_candidate_and_commission(self):
        api = APIClient()
        for email in ('kandydat@demo.local', 'komisja@demo.local'):
            res = api.post('/api/login', {'email': email, 'password': self.demo_pw, 'desktop_admin_only': True}, format='json')
            self.assertEqual(res.status_code, 400, email)
            self.assertIn('wyłącznie dla administratorów', str(res.data))
        ok = api.post('/api/login', {'email': 'admin@demo.local', 'password': self.demo_pw, 'desktop_admin_only': True}, format='json')
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()['user']['role'], 'admin')

    def test_candidate_portal_pages_and_role_isolation(self):
        client, resp = self._web_login('kandydat@demo.local')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/pulpit')
        self.assertTrue(client.cookies[COOKIE_NAME]['httponly'])
        self.assertEqual(client.cookies[COOKIE_NAME]['samesite'], 'Lax')

        for url in ('/pulpit', '/profil', '/zgloszenia', '/harmonogram', '/akademiki', '/powiadomienia', '/bezpieczenstwo'):
            page = client.get(url)
            self.assertEqual(page.status_code, 200, url)

        self.assertEqual(client.get('/komisja/pulpit').status_code, 403)

    def test_candidate_profile_data_geoportal_photos_and_all_documents_persist(self):
        """Szczegółowo weryfikuje dane osobowe, PESEL, Geoportal, egzaminy, zdjęcie i wszystkie 5 rodzajów dokumentów profilowych."""
        client = Client()
        pesel = demo_pesel(991002)
        reg = client.post('/rejestracja', {
            'first_name': 'Ewa', 'last_name': 'Nowak', 'email': 'ewa.full@example.com',
            'notification_email': 'ewa.notify@example.com', 'password': 'VeryStrongPassword1!',
            'pesel': pesel, 'phone': '500600700',
            'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '5', 'postal_code': '31-155',
        })
        self.assertEqual(reg.status_code, 201)
        user = User.objects.get(email='ewa.full@example.com')

        # 1. Aktualizacja danych osobowych, portfolio, dyplomu, średniej (z przecinkiem) i egzaminów (podstawowy + rozszerzony)
        upd = client.post('/profil', {
            'op': 'save',
            'first_name': 'Ewa Maria', 'last_name': 'Nowak-Kowalska',
            'phone': '+48 501 602 703', 'portfolio_url': 'https://github.com/ewa-pk',
            'notification_email': 'ewa.alerts@example.com',
            'city': 'Rzeszów', 'street': 'Rynek', 'building': '1', 'apartment': '2A', 'postal_code': '35-064',
            'diploma': 'inżynier informatyki', 'average': '4,75',
            'exam_level': ['basic', 'extended', 'extended'],
            'exam_subject': ['matematyka', 'matematyka', 'informatyka'],
            'exam_value': ['96', '88', '94'],
        })
        self.assertEqual(upd.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.first_name, 'Ewa Maria')
        self.assertEqual(user.last_name, 'Nowak-Kowalska')
        contact = CandidateContact.objects.get(user=user)
        self.assertEqual(contact.phone, '+48501602703')
        self.assertEqual(contact.portfolio_url, 'https://github.com/ewa-pk')
        self.assertEqual(contact.notification_email, 'ewa.alerts@example.com')
        res = Residence.objects.get(user=user)
        self.assertEqual((res.city, res.building, res.apartment, res.postal_code), ('Rzeszów', '1', '2A', '35-064'))
        self.assertEqual(Diploma.objects.get(user=user).title, 'inżynier informatyki')
        self.assertEqual(user.exam_results.count(), 3)

        # 2. Niezgodność kodu pocztowego w Geoportalu wyświetla sugestię, a ponowne save_and_locate zapisuje współrzędne
        with patch('admissions.profiles.geocode', side_effect=profiles.PostalCodeMismatch('35-065')):
            mismatch = client.post('/profil', {
                'op': 'save_and_locate',
                'first_name': 'Ewa Maria', 'last_name': 'Nowak-Kowalska',
                'phone': '+48 501 602 703', 'portfolio_url': '', 'notification_email': '',
                'city': 'Rzeszów', 'street': 'Rynek', 'building': '1', 'apartment': '2A', 'postal_code': '35-064',
                'diploma': 'inżynier informatyki', 'average': '4.75',
                'exam_level': ['basic'], 'exam_subject': ['matematyka'], 'exam_value': ['96'],
            })
            self.assertEqual(mismatch.status_code, 200)
            self.assertContains(mismatch, '35-065')

        with patch('admissions.profiles.geocode', return_value=(Decimal('50.037453'), Decimal('22.004717'))):
            located = client.post('/profil', {
                'op': 'save_and_locate',
                'first_name': 'Ewa Maria', 'last_name': 'Nowak-Kowalska',
                'phone': '+48 501 602 703', 'portfolio_url': '', 'notification_email': '',
                'city': 'Rzeszów', 'street': 'Rynek', 'building': '1', 'apartment': '2A', 'postal_code': '35-065',
                'diploma': 'inżynier informatyki', 'average': '4.75',
                'exam_level': ['basic', 'extended'], 'exam_subject': ['matematyka', 'informatyka'], 'exam_value': ['96', '94'],
            })
            self.assertEqual(located.status_code, 302)
            res.refresh_from_db()
            self.assertIsNotNone(res.latitude)

        # 3. Przesyłanie zdjęcia: odrzucenie zbyt małego obrazu, akceptacja poprawnego PNG, podmiana na v2 i podgląd inline
        bad_photo = SimpleUploadedFile('tiny.png', _png_bytes(50, 50), content_type='image/png')
        r_bad = client.post('/profil/zdjecie', {'file': bad_photo}, follow=True)
        self.assertEqual(ProfilePhoto.objects.filter(user=user).count(), 0)
        self.assertContains(r_bad, '200')

        p1 = SimpleUploadedFile('portret1.png', _png_bytes(240, 240, (10, 40, 90)), content_type='image/png')
        self.assertEqual(client.post('/profil/zdjecie', {'file': p1}).status_code, 302)
        p2 = SimpleUploadedFile('portret2.png', _png_bytes(240, 240, (80, 20, 40)), content_type='image/png')
        self.assertEqual(client.post('/profil/zdjecie', {'file': p2}).status_code, 302)
        latest_photo = ProfilePhoto.objects.filter(user=user).order_by('-version').first()
        self.assertEqual(latest_photo.version, 2)
        img_resp = client.get(f'/pliki/zdjecie/{latest_photo.id}')
        self.assertEqual(img_resp.status_code, 200)
        self.assertEqual(img_resp['Content-Type'], 'image/png')

        # 4. Przesłanie wszystkich 5 rodzajów dokumentów profilowych, odrzucenie zamaskowanego pliku EXE i weryfikacja pobrania inline
        exe_fake = SimpleUploadedFile('evil.pdf', b'MZ\x90\x00notapdf', content_type='application/pdf')
        r_exe = client.post('/profil/dokument', {'kind': 'education', 'file': exe_fake}, follow=True)
        self.assertEqual(ProfileDocument.objects.filter(user=user, kind='education').count(), 0)
        self.assertContains(r_exe, 'PDF')

        for kind, _ in ProfileDocument.Kind.choices:
            doc_file = SimpleUploadedFile(f'{kind}.pdf', _pdf_bytes(f'Plik {kind}'), content_type='application/pdf')
            resp_doc = client.post('/profil/dokument', {'kind': kind, 'file': doc_file})
            self.assertEqual(resp_doc.status_code, 302, kind)
        self.assertEqual(ProfileDocument.objects.filter(user=user).count(), 5)

        # Podmiana dokumentu wykształcenia -> wersja 2 i podgląd inline
        edu2 = SimpleUploadedFile('matura_v2.pdf', _pdf_bytes('Nowa matura v2'), content_type='application/pdf')
        client.post('/profil/dokument', {'kind': 'education', 'file': edu2})
        latest_edu = ProfileDocument.objects.filter(user=user, kind='education').order_by('-version').first()
        self.assertEqual(latest_edu.version, 2)
        dl = client.get(f'/pliki/profil/{latest_edu.id}')
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl['Content-Type'], 'application/pdf')

    def test_full_web_application_lifecycle_candidate_and_commission(self):
        """Pełny przepływ E2E w portalu: szkic -> opłata -> złożenie -> zwrot -> ponowne złożenie -> weryfikacja -> akademiki -> powiadomienia."""
        cand, _ = self._web_login('kandydat@demo.local')
        comm, _ = self._web_login('komisja@demo.local')
        user = User.objects.get(email='kandydat@demo.local')

        # Wybór otwartej oferty bez obowiązkowego portfolio, na którą Anna jeszcze nie aplikowała
        applied_ids = set(Application.objects.filter(candidate=user).values_list('offer_id', flat=True))
        offer = Offer.objects.filter(degree='I', mode='S', state='open', portfolio_required=False).exclude(id__in=applied_ids).first()
        created = cand.post(f'/zgloszenia/utworz/{offer.id}')
        self.assertEqual(created.status_code, 302)
        app_id = int(created['Location'].rstrip('/').split('/')[-1])

        # Złożenie zgłoszenia bez potwierdzenia opłaty kończy się komunikatem błędu flash
        fail_sub = cand.post(f'/zgloszenia/{app_id}', {'op': 'submit'}, follow=True)
        self.assertEqual(fail_sub.status_code, 200)
        self.assertContains(fail_sub, 'przelewu')

        # Przesłanie pliku PDF z potwierdzeniem opłaty bezpośrednio w zgłoszeniu i złożenie wniosku
        fee_pdf = SimpleUploadedFile('przelew.pdf', _pdf_bytes('Przelew 85 zl'), content_type='application/pdf')
        self.assertEqual(cand.post(f'/zgloszenia/{app_id}', {'op': 'upload_fee', 'file': fee_pdf}).status_code, 302)
        self.assertEqual(cand.post(f'/zgloszenia/{app_id}', {'op': 'submit'}).status_code, 302)
        app_obj = Application.objects.get(pk=app_id)
        self.assertEqual(app_obj.status, 'submitted')

        # Komisja przegląda zgłoszenie i zwraca je do poprawy, kandydatka ponownie składa, a komisja zatwierdza
        rev_page = comm.get(f'/komisja/weryfikacja/{app_id}')
        self.assertEqual(rev_page.status_code, 200)
        photo = services.current_photo(user.id)

        ret = comm.post(f'/komisja/weryfikacja/{app_id}', {
            'op': 'correct',
            'feedback': 'Proszę dołączyć wyraźniejszy skan przelewu.',
            'expected_revision': str(app_obj.revision),
            'expected_photo_id': str(photo.id),
        })
        self.assertEqual(ret.status_code, 302)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, 'correction')

        # Kandydatka odczytuje jedno powiadomienie. Pozostałe pozostają nieprzeczytane.
        unread = user.notifications.filter(read=False)
        count = unread.count()
        notice = unread.get(title='Weryfikacja zgłoszenia', target_application_id=app_id)
        self.assertGreater(count, 1)
        self.assertContains(cand.get('/powiadomienia'), f'/zgloszenia/{app_id}?campaign_id=')
        self.assertEqual(cand.post('/powiadomienia', {'notification_id': notice.pk}).status_code, 302)
        self.assertEqual(unread.count(), count - 1)

        # Ponowne złożenie zgłoszenia przez kandydatkę
        self.assertEqual(cand.post(f'/zgloszenia/{app_id}', {'op': 'submit'}).status_code, 302)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, 'submitted')

        # Komisja zatwierdza opłatę i zdjęcie kandydata
        ver = comm.post(f'/komisja/weryfikacja/{app_id}', {
            'op': 'verify',
            'payment_matches': 'on',
            'photo_approved': 'on',
            'portfolio_grade': 'accepted' if offer.portfolio_required else 'none',
            'bonus_category': '',
            'feedback': 'Wszystko poprawne.',
            'expected_revision': str(app_obj.revision),
            'expected_photo_id': str(photo.id),
        })
        self.assertEqual(ver.status_code, 302)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, 'verified')

        # Komisja sprawdza częściowy widok rankingu na żywo, statystyki akademików oraz eksport CSV
        live = comm.get(f'/komisja/ranking/{offer.id}?partial=1', HTTP_HX_REQUEST='true')
        self.assertEqual(live.status_code, 200)
        self.assertContains(live, 'Anna Kowalska')
        version = live.context['ranking_version']
        self.assertEqual(comm.get(f'/komisja/ranking/{offer.id}?partial=1&version={version}', HTTP_HX_REQUEST='true').status_code, 204)
        offer.capacity += 1
        offer.save(update_fields=['capacity'])
        changed_live = comm.get(f'/komisja/ranking/{offer.id}?partial=1&version={version}', HTTP_HX_REQUEST='true')
        self.assertNotEqual(changed_live.context['ranking_version'], version)
        self.assertEqual(comm.get('/komisja/akademiki').status_code, 200)
        csv_url = f'/komisja/kierunki/{offer.id}/przyjeci.csv'
        self.assertEqual(cand.get(csv_url).status_code, 403)
        csv_resp = comm.get(csv_url)
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('text/csv', csv_resp['Content-Type'])

        # Kandydatka składa, zmienia preferencję oraz wycofuje wniosek o akademik
        self.assertEqual(cand.post('/akademiki', {'op': 'apply', 'preferred': 'DS2'}).status_code, 302)
        h_req = HousingApplication.objects.get(candidate=user, campaign=offer.campaign)
        self.assertEqual((h_req.preferred_id, h_req.status), ('DS2', 'pending'))
        self.assertEqual(cand.post('/akademiki', {'op': 'apply', 'preferred': 'DS4'}).status_code, 302)
        h_req.refresh_from_db()
        self.assertEqual(h_req.preferred_id, 'DS4')
        self.assertEqual(cand.post('/akademiki', {'op': 'withdraw'}).status_code, 302)
        h_req.refresh_from_db()
        self.assertEqual(h_req.status, 'withdrawn')

    def test_web_totp_setup_enable_login_disable_and_sync_endpoint(self):
        from datetime import datetime
        clock = [1800000010]
        verify = pyotp.TOTP.verify
        with patch('admissions.api.time.time', side_effect=lambda: clock[0]), \
             patch('web.views_public.time.time', side_effect=lambda: clock[0]), \
             patch.object(pyotp.TOTP, 'now', lambda self: self.at(clock[0])), \
             patch.object(pyotp.TOTP, 'verify', lambda self, otp, for_time=None, valid_window=0: verify(self, otp, datetime.fromtimestamp(clock[0]), valid_window)):
            cand, _ = self._web_login('kandydat@demo.local')
            # Punkt /sync zwraca 204 przy braku zmian oraz 200 przy rozbieżnej rewizji
            from admissions.api import workspace_revision
            user = User.objects.get(email='kandydat@demo.local')
            rev = workspace_revision()
            unread = user.notifications.filter(read=False).count()
            self.assertEqual(cand.get(f'/sync?rev={rev}&unread={unread}').status_code, 204)
            self.assertEqual(cand.get('/sync?rev=0&unread=0').status_code, 200)

            # Konfiguracja TOTP -> renderowanie kodu QR SVG -> aktywacja -> blokada replay -> wyłączenie w kolejnym oknie
            setup = cand.post('/bezpieczenstwo', {'op': 'setup'})
            self.assertEqual(setup.status_code, 200)
            self.assertContains(setup, '<svg')
            user = User.objects.get(email='kandydat@demo.local')
            secret = user.totp_pending
            self.assertTrue(secret)

            code = pyotp.TOTP(secret).now()
            enable = cand.post('/bezpieczenstwo', {'op': 'enable', 'code': code})
            self.assertEqual(enable.status_code, 200)
            user.refresh_from_db()
            self.assertEqual(user.totp_secret, secret)

            # Powtórne użycie tego samego kodu do wyłączenia w tym samym oknie zostaje zablokowane
            replay_dis = cand.post('/bezpieczenstwo', {'op': 'disable', 'password': self.demo_pw, 'code': code})
            self.assertEqual(replay_dis.status_code, 200)
            user.refresh_from_db()
            self.assertEqual(user.totp_secret, secret)

            # Wyłączenie weryfikacji TOTP świeżym kodem (+30 s)
            clock[0] += 30
            dis = cand.post('/bezpieczenstwo', {'op': 'disable', 'password': self.demo_pw, 'code': pyotp.TOTP(secret).now()})
            self.assertEqual(dis.status_code, 302)
            user.refresh_from_db()
            self.assertEqual(user.totp_secret, '')

    def test_commission_batch_preview_and_commit(self):
        comm, _ = self._web_login('komisja@demo.local')
        submitted = list(Application.objects.filter(status='submitted', bonus_claimed=False, offer__portfolio_required=False)[:2])
        self.assertTrue(submitted)
        ids = [str(a.id) for a in submitted]
        prev = comm.post('/komisja/zbiorczo', {
            'operation': 'verify', 'mode': 'preview', 'ids': ids,
            'payment_matches': 'on', 'photo_approved': 'on',
        })
        self.assertEqual(prev.status_code, 200)
        self.assertContains(prev, 'Gotowe')
        # Podgląd (dry-run) został wycofany — zgłoszenie nadal ma status submitted
        self.assertEqual(Application.objects.get(pk=submitted[0].id).status, 'submitted')

        commit = comm.post('/komisja/zbiorczo', {
            'operation': 'verify', 'mode': 'commit', 'ids': ids, 'ready_ids': ids,
            'payment_matches': 'on', 'photo_approved': 'on',
        })
        self.assertEqual(commit.status_code, 200)
        self.assertEqual(Application.objects.get(pk=submitted[0].id).status, 'verified')

    def test_commission_queue_paginates_filtered_results_and_can_preview_all_pending(self):
        commission, _ = self._web_login('komisja@demo.local')
        query = '?q=%40demo.local&mode=S'
        path = '/komisja/weryfikacja' + query
        matching = Application.objects.filter(
            offer__campaign=services.current_campaign(), offer__mode='S',
            candidate__email__icontains='@demo.local',
        ).exclude(status=Application.Status.DRAFT)
        expected = list(matching.order_by('-created_at', '-id').values_list('id', flat=True)[50:100])
        first = commission.get(path)
        self.assertEqual(len(first.context['apps']), 50)
        self.assertContains(first, 'Podgląd wszystkich oczekujących')
        second = commission.get(path + '&page=2', HTTP_HX_REQUEST='true')
        self.assertEqual([app['id'] for app in second.context['apps']], expected)
        self.assertNotContains(second, '<!DOCTYPE html>')

        pending = matching.filter(status=Application.Status.SUBMITTED).order_by('id')
        payload = {'operation': 'verify', 'selection': 'all-filtered'}
        preview = commission.post('/komisja/zbiorczo' + query, payload)
        self.assertEqual(preview.context['ids'], list(pending.values_list('id', flat=True)))
        self.assertGreater(preview.context['selected_count'], 1)
        self.assertIsNone(preview.context['result'])
        with patch.object(services, 'BATCH_OPERATION_LIMIT', 1):
            rejected = commission.post('/komisja/zbiorczo' + query, payload)
        self.assertRedirects(rejected, '/komisja/weryfikacja?q=%40demo.local&status=&mode=S',
                             fetch_redirect_response=False)

    def test_admin_rescue_actions_revoke_web_sessions_and_audit(self):
        web_client, resp = self._web_login('kandydat@demo.local')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(web_client.get('/pulpit').status_code, 200)

        candidate = User.objects.get(email='kandydat@demo.local')
        candidate.totp_secret = pyotp.random_base32()
        candidate.save(update_fields=['totp_secret'])

        admin = self._api_admin()
        search = admin.get('/api/users?q=kandydat@demo.local')
        self.assertEqual(search.status_code, 200)
        self.assertTrue(any(u['email'] == 'kandydat@demo.local' and u['totp_enabled'] for u in search.json()))

        reset = admin.post('/api/action', {'action': 'admin_reset_recovery', 'user_id': candidate.id}, format='json')
        self.assertEqual(reset.status_code, 200)
        self.assertTrue(reset.json()['recovery_code'])
        self.assertEqual(Session.objects.filter(user=candidate).count(), 0)
        self.assertEqual(web_client.get('/pulpit').status_code, 302)
        self.assertTrue(AuditEvent.objects.filter(action='account.recovery_reset_by_admin', entity=str(candidate.id)).exists())

        disable = admin.post('/api/action', {'action': 'admin_disable_totp', 'user_id': candidate.id}, format='json')
        self.assertEqual(disable.status_code, 200)
        candidate.refresh_from_db()
        self.assertEqual(candidate.totp_secret, '')
        self.assertTrue(AuditEvent.objects.filter(action='account.totp_disabled_by_admin', entity=str(candidate.id)).exists())

        # Po unieważnieniu sesji odpytywanie HTMX /sync kieruje na /logowanie z właściwą stroną (nigdy next=/sync)
        revoked_sync = web_client.get(
            '/sync?rev=0&unread=0',
            HTTP_HX_REQUEST='true',
            HTTP_HX_CURRENT_URL='http://testserver/pulpit',
        )
        self.assertEqual(revoked_sync.status_code, 401)
        self.assertEqual(revoked_sync['HX-Redirect'], '/logowanie?next=%2Fpulpit')

        # Również bezpośrednie żądanie /sync bez nagłówka HX-Current-URL nigdy nie wpisuje /sync jako celu powrotu
        revoked_sync_no_curr = web_client.get('/sync?rev=0&unread=0', HTTP_HX_REQUEST='true')
        self.assertEqual(revoked_sync_no_curr.status_code, 401)
        self.assertEqual(revoked_sync_no_curr['HX-Redirect'], '/logowanie')

        # Ponowne logowanie po zakończeniu sesji (nawet przy wymuszonym next=/sync) trafia na pełny /pulpit
        relogin = web_client.post('/logowanie', {
            'email': 'kandydat@demo.local', 'password': self.demo_pw, 'next': '/sync?rev=0&unread=0',
        })
        self.assertEqual(relogin.status_code, 302)
        self.assertEqual(relogin['Location'], '/pulpit')
        self.assertEqual(web_client.get('/pulpit').status_code, 200)

        # Bezpośrednia nawigacja przeglądarki na /sync (Accept: text/html) przekierowuje na /pulpit
        direct_sync = web_client.get('/sync?rev=0&unread=0', HTTP_ACCEPT='text/html,application/xhtml+xml')
        self.assertEqual(direct_sync.status_code, 302)
        self.assertEqual(direct_sync['Location'], '/pulpit')

        # Logowanie komisji po wygaśnięciu sesji kandydata (?next=/pulpit) nie powoduje 403, tylko kieruje na /komisja/pulpit
        comm_client = Client()
        cross_role = comm_client.post('/logowanie', {
            'email': 'komisja@demo.local', 'password': self.demo_pw, 'next': '/pulpit',
        })
        self.assertEqual(cross_role.status_code, 302)
        self.assertEqual(cross_role['Location'], '/komisja/pulpit')

    def test_candidate_cannot_be_promoted_to_staff_and_admin_can_create_staff(self):
        admin = self._api_admin()
        # Nawet nowo utworzonego kandydata bez zgłoszeń nie można awansować na konto pracownika
        fresh_candidate = User.objects.create_user(
            username='nowy.kandydat@example.com', email='nowy.kandydat@example.com',
            first_name='Marek', last_name='Nowy', password='VeryStrongPassword1!', role=User.Role.CANDIDATE,
        )
        for target_role in ('commission', 'admin'):
            res = admin.post('/api/action', {'action': 'role', 'user_id': fresh_candidate.id, 'role': target_role}, format='json')
            self.assertEqual(res.status_code, 400, target_role)
            self.assertIn('Konta kandydata nie można', str(res.data))
        fresh_candidate.refresh_from_db()
        self.assertEqual(fresh_candidate.role, User.Role.CANDIDATE)

        # Pracownika nie można zdegradować do roli kandydata
        commission = User.objects.get(email='komisja@demo.local')
        demote = admin.post('/api/action', {'action': 'role', 'user_id': commission.id, 'role': 'candidate'}, format='json')
        self.assertEqual(demote.status_code, 400)

        # Administrator tworzy oddzielne konto pracownicze i przełącza role pracownicze (F02)
        created = admin.post('/api/action', {
            'action': 'create_staff',
            'first_name': 'Tomasz', 'last_name': 'Komisyjny',
            'email': 'tomasz.komisja@pk.edu.pl',
            'password': 'StaffPassword2027!',
            'role': 'commission',
        }, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertTrue(created.json()['recovery_code'])
        staff_id = created.json()['user']['id']
        self.assertTrue(AuditEvent.objects.filter(action='account.staff_created', entity=str(staff_id)).exists())

        promoted = admin.post('/api/action', {'action': 'role', 'user_id': staff_id, 'role': 'admin'}, format='json')
        self.assertEqual(promoted.status_code, 200)
        self.assertEqual(User.objects.get(pk=staff_id).role, User.Role.ADMIN)
        self.assertTrue(AuditEvent.objects.filter(action='account.role', entity=str(staff_id)).exists())

    def test_security_headers_open_redirect_demo_password_and_post_logout(self):
        from networking import CloudflareTunnel
        guest = Client()
        login_page = guest.get('/logowanie')
        self.assertEqual(login_page.status_code, 200)
        # Utwardzanie bezpieczeństwa: nagłówki i no-store na stronie logowania oraz brak wycieku demo_password w HTML
        self.assertEqual(login_page['X-Frame-Options'], 'DENY')
        self.assertEqual(login_page['X-Content-Type-Options'], 'nosniff')
        self.assertIn("frame-ancestors 'none'", login_page['Content-Security-Policy'])
        self.assertIn('no-store', login_page['Cache-Control'])
        self.assertIn('strict-origin-when-cross-origin', login_page['Referrer-Policy'])
        self.assertIn('camera=()', login_page['Permissions-Policy'])
        self.assertNotContains(login_page, self.demo_pw)

        # Szybkie logowanie demo po stronie serwera działa dla kandydata/komisji i blokuje administratora
        bad_demo = guest.post('/logowanie', {'demo_account': 'admin@demo.local'})
        self.assertEqual(bad_demo.status_code, 200)
        self.assertNotIn(COOKIE_NAME, guest.cookies)
        with patch('web.views_public.demo_password_value', return_value=self.demo_pw):
            ok_demo = guest.post('/logowanie', {'demo_account': 'kandydat@demo.local', 'next': '//evil.example/phish'})
        self.assertEqual(ok_demo.status_code, 302)
        self.assertEqual(ok_demo['Location'], '/pulpit')

        # Blokada podatności Open Redirect również w punktach końcowych przesyłania plików
        bad_next = guest.post('/profil/zdjecie', {'next': '//evil.example/x'})
        self.assertEqual(bad_next.status_code, 302)
        self.assertEqual(bad_next['Location'], '/profil')

        # Niepoprawne parametry /sync nigdy nie powodują błędu HTTP 500
        self.assertIn(guest.get('/sync?rev=abc&unread=notanint').status_code, (200, 204))

        # GET /wyloguj NIE usuwa sesji (ochrona przed CSRF logout), natomiast POST /wyloguj kończy sesję
        self.assertEqual(guest.get('/wyloguj').status_code, 302)
        self.assertEqual(guest.get('/pulpit').status_code, 200)
        self.assertEqual(guest.post('/wyloguj').status_code, 302)
        self.assertEqual(guest.get('/pulpit').status_code, 302)

        # CloudflareTunnel odrzuca cele inne niż adresy loopback
        with self.assertRaises(ValueError):
            CloudflareTunnel('https://evil.example:443')

    def test_admin_content_tuition_dorms_and_schedule_editing(self):
        import tempfile
        from datetime import timedelta
        from django.test import override_settings
        from admissions.models import Dormitory, Program, Round

        with tempfile.TemporaryDirectory(prefix='pk-editorial-test-') as tmpdir:
            with override_settings(DATA_DIR=tmpdir):
                admin = self._api_admin()
                comm_api = APIClient()
                tok = comm_api.post('/api/login', {'email': 'komisja@demo.local', 'password': self.demo_pw}, format='json').json()['token']
                comm_api.credentials(HTTP_AUTHORIZATION='Bearer ' + tok)

                # Komisja nie ma dostępu do administracyjnych akcji edycji treści
                self.assertEqual(comm_api.post('/api/action', {
                    'action': 'admin_update_dormitory', 'code': 'DS1', 'name': 'X', 'address': 'Y', 'description': 'Z', 'seats': 450,
                }, format='json').status_code, 403)

                # 1. Edycja opisu kierunku, historii (story) oraz czesnego na studiach płatnych
                paid_offer = Offer.objects.filter(mode='N', degree='I').select_related('program').first()
                free_offer = Offer.objects.filter(mode='S', degree='I', program=paid_offer.program).first()
                prog = paid_offer.program

                # Odrzucenie ustawienia czesnego dla bezpłatnych studiów stacjonarnych
                bad_free = admin.post('/api/action', {
                    'action': 'admin_update_program', 'program_id': prog.id,
                    'description': prog.description, 'offer_tuitions': {str(free_offer.id): '2500'},
                }, format='json')
                self.assertEqual(bad_free.status_code, 400)

                upd_prog = admin.post('/api/action', {
                    'action': 'admin_update_program', 'program_id': prog.id,
                    'description': 'Zaktualizowany opis kierunku dla nowego rocznika.',
                    'source': 'https://pk.edu.pl/kierunek-test',
                    'story': {'lead': 'Nowy lead kierunku.', 'project': 'Nowy projekt.', 'career': 'Nowa kariera.'},
                    'offer_tuitions': {str(paid_offer.id): '4890,50'},
                }, format='json')
                self.assertEqual(upd_prog.status_code, 200)
                paid_offer.refresh_from_db()
                self.assertEqual(paid_offer.tuition_per_semester, Decimal('4890.50'))
                web_offer = Client().get(f'/kierunki/{paid_offer.id}')
                self.assertContains(web_offer, '4890.50')
                self.assertContains(web_offer, 'Nowy lead kierunku.')
                self.assertTrue(AuditEvent.objects.filter(action='program.updated', entity=str(prog.id)).exists())

                # 2. Edycja danych domu studenckiego (DS1)
                upd_dorm = admin.post('/api/action', {
                    'action': 'admin_update_dormitory', 'code': 'DS1',
                    'name': 'Rumcajs Po Remoncie', 'address': 'ul. Skarżyńskiego 3A',
                    'description': 'Zmodernizowane pokoje 1- i 2-osobowe.', 'seats': 465,
                }, format='json')
                self.assertEqual(upd_dorm.status_code, 200)
                ds1 = Dormitory.objects.get(pk='DS1')
                self.assertEqual((ds1.name, ds1.seats), ('Rumcajs Po Remoncie', 465))
                self.assertTrue(AuditEvent.objects.filter(action='dormitory.updated', entity='DS1').exists())

                # 3. Edycja poradników, linków i wykładowców oraz odrzucanie niebezpiecznych schematów URL (ochrona XSS)
                bad_url = admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'discover',
                    'payload': {
                        'links': {'informator_url': 'javascript:alert(1)', 'syllabus_url': 'https://pk.edu.pl/',
                                  'pg_source': 'https://pk.edu.pl/', 'fees_url': 'https://pk.edu.pl/'},
                        'cards': [{'title': 'A', 'description': 'B', 'action': 'C', 'url': 'https://pk.edu.pl/'}],
                    },
                }, format='json')
                self.assertEqual(bad_url.status_code, 400)

                ed_before = admin.get('/api/editorial').json()
                disc_payload = ed_before['discover']
                disc_payload['cards'][0]['title'] = 'Nowy kafelek FutureLab 2028'
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'discover', 'payload': disc_payload,
                }, format='json').status_code, 200)
                self.assertContains(Client().get('/odkryj'), 'Nowy kafelek FutureLab 2028')

                krk_payload = ed_before['krakow']
                krk_payload['sections'][0]['places'][0]['title'] = 'Rynek Główny — Edycja 2028'
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'krakow', 'payload': krk_payload,
                }, format='json').status_code, 200)
                self.assertContains(Client().get('/krakow'), 'Rynek Główny — Edycja 2028')

                lect_payload = {'radon_url': 'https://radon.nauka.gov.pl/', 'people': ed_before['lecturers']['people']}
                lect_payload['people'][0]['name'] = 'prof. dr hab. inż. Lena Sadowska'
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'lecturers', 'payload': lect_payload,
                }, format='json').status_code, 200)
                self.assertEqual(Client().get('/api/lecturers').json()['people'][0]['name'], 'prof. dr hab. inż. Lena Sadowska')
                self.assertContains(Client().get('/wykladowcy'), 'prof. dr hab.')
                self.assertEqual(Client().post('/api/lecturers', {}).status_code, 405)

                # Reset treści redakcyjnych przywraca wartości domyślne
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_reset_editorial', 'section': 'all',
                }, format='json').status_code, 200)
                self.assertNotContains(Client().get('/odkryj'), 'Nowy kafelek FutureLab 2028')

                # 4. Nazwa edycji edytowalna w trakcie otwartej rekrutacji; daty tur zablokowane po starcie, dozwolone w planowaniu
                campaign = services.current_campaign()
                rename = admin.post('/api/action', {
                    'action': 'admin_update_campaign_schedule', 'campaign_id': campaign.id,
                    'name': 'Rekrutacja PK 2027/2028 (Zaktualizowana)',
                }, format='json')
                self.assertEqual(rename.status_code, 200)
                campaign.refresh_from_db()
                self.assertEqual(campaign.name, 'Rekrutacja PK 2027/2028 (Zaktualizowana)')

                # Próba zmiany harmonogramu tur po rozpoczęciu edycji zostaje odrzucona
                rounds_payload = [{
                    'id': r.id, 'start': r.start.isoformat(),
                    'application_end': r.application_end.isoformat(), 'end': r.end.isoformat(),
                } for r in campaign.rounds.all()]
                blocked_sched = admin.post('/api/action', {
                    'action': 'admin_update_campaign_schedule', 'campaign_id': campaign.id,
                    'name': campaign.name, 'rounds': rounds_payload,
                }, format='json')
                self.assertEqual(blocked_sched.status_code, 400)

                # W nowej edycji planowanej (bez zgłoszeń i publikacji, przed I turą) przesunięcie tur działa i pilnuje wspólnego końca
                plan_camp = Campaign.objects.create(
                    name='Planowanie 2028/2029',
                    start=campaign.start + timedelta(days=365),
                    end=campaign.end + timedelta(days=365),
                    demo_clock=campaign.start + timedelta(days=350),
                )
                created_rounds = []
                for deg, num, d0, d1, d2 in [
                    ('I', 1, 0, 15, 20), ('I', 2, 20, 35, 40), ('I', 3, 40, 55, 60),
                    ('II', 1, 0, 25, 30), ('II', 2, 30, 55, 60),
                    ('PG', 1, 0, 25, 30), ('PG', 2, 30, 55, 60),
                ]:
                    created_rounds.append(Round.objects.create(
                        campaign=plan_camp, degree=deg, number=num,
                        start=plan_camp.start + timedelta(days=d0),
                        application_end=plan_camp.start + timedelta(days=d1),
                        end=plan_camp.start + timedelta(days=d2),
                    ))
                shifted = [{
                    'id': r.id,
                    'start': (r.start + timedelta(days=2)).isoformat(),
                    'application_end': (r.application_end + timedelta(days=2)).isoformat(),
                    'end': (r.end + timedelta(days=2)).isoformat(),
                } for r in created_rounds]
                ok_sched = admin.post('/api/action', {
                    'action': 'admin_update_campaign_schedule', 'campaign_id': plan_camp.id,
                    'name': 'Planowanie 2028/2029 (Przesunięte)', 'rounds': shifted,
                }, format='json')
                self.assertEqual(ok_sched.status_code, 200)
                plan_camp.refresh_from_db()
                self.assertEqual(plan_camp.name, 'Planowanie 2028/2029 (Przesunięte)')
                self.assertTrue(AuditEvent.objects.filter(action='campaign.schedule_updated', entity=str(plan_camp.id)).exists())

    def test_editorial_media_upload_security_and_visual_cms(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        def make_img(fmt='JPEG', size=(640, 420), color=(24, 92, 168)):
            buf = BytesIO()
            mode = 'RGBA' if fmt == 'PNG' else 'RGB'
            Image.new(mode, size, color).save(buf, format=fmt)
            return buf.getvalue()

        with TemporaryDirectory() as tmpdir:
            with override_settings(DATA_DIR=Path(tmpdir)):
                admin = self._api_admin()
                cand = APIClient()
                cand_tok = cand.post('/api/login', {'email': 'kandydat@demo.local', 'password': self.demo_pw}, format='json').json()['token']
                cand.credentials(HTTP_AUTHORIZATION='Bearer ' + cand_tok)

                # Przesyłanie mediów redakcyjnych przez osoby niebędące administratorami jest odrzucane
                denied = cand.post('/api/editorial/media', {
                    'kind': 'photo',
                    'file': SimpleUploadedFile('pic.jpg', make_img('JPEG'), content_type='image/jpeg'),
                })
                self.assertEqual(denied.status_code, 403)

                # Pliki SVG / ze skryptami są odrzucane (ochrona przed XSS)
                svg_bad = admin.post('/api/editorial/media', {
                    'kind': 'photo',
                    'file': SimpleUploadedFile('evil.svg', b'<svg onload="alert(1)"/>', content_type='image/svg+xml'),
                })
                self.assertEqual(svg_bad.status_code, 400)

                # Poprawne przesłanie banera (JPEG) i awatara (przycinanego do 512x512)
                up_banner = admin.post('/api/editorial/media', {
                    'kind': 'banner',
                    'file': SimpleUploadedFile('hero.jpg', make_img('JPEG', (900, 500)), content_type='image/jpeg'),
                })
                self.assertEqual(up_banner.status_code, 201)
                banner_ref = up_banner.json()['image']
                banner_url = up_banner.json()['url']
                self.assertTrue(banner_ref.startswith('media/'))
                self.assertTrue(banner_url.startswith('/api/editorial/media/'))

                up_avatar = admin.post('/api/editorial/media', {
                    'kind': 'avatar',
                    'file': SimpleUploadedFile('portrait.png', make_img('PNG', (800, 600), (10, 120, 90, 255)), content_type='image/png'),
                })
                self.assertEqual(up_avatar.status_code, 201)
                avatar_ref = up_avatar.json()['image']
                avatar_url = up_avatar.json()['url']
                with Image.open(Path(tmpdir) / 'editorial_media' / avatar_ref.split('/', 1)[1]) as saved_avatar:
                    self.assertEqual(saved_avatar.size, (512, 512))

                # Serwowanie przesłanych mediów działa z nagłówkiem nosniff; path traversal i nieznane pliki zwracają 404
                served = Client().get(banner_url)
                self.assertEqual(served.status_code, 200)
                self.assertEqual(served['X-Content-Type-Options'], 'nosniff')
                self.assertGreater(len(b''.join(served.streaming_content)), 100)
                if getattr(served, 'file_to_stream', None):
                    served.file_to_stream.close()
                self.assertEqual(Client().get('/api/editorial/media/../../local.json').status_code, 404)
                self.assertEqual(Client().get('/api/editorial/media/evil.svg').status_code, 404)

                # Zastosowanie przesłanych grafik w sekcjach Odkryj PK, Kraków, slajdach pulpitu, karcie kierunku i portrecie wykładowcy
                ed = admin.get('/api/editorial').json()
                disc = ed['discover']
                disc['hero']['title'] = 'Odkryj PK — Nowa Kampania'
                disc['hero']['image'] = banner_ref
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'discover', 'payload': disc,
                }, format='json').status_code, 200)
                disc_html = Client().get('/odkryj').content.decode('utf-8')
                self.assertIn('Odkryj PK — Nowa Kampania', disc_html)
                self.assertIn(banner_url, disc_html)

                krk = ed['krakow']
                krk['sections'][0]['places'].append({
                    'slug': 'nowa-huta', 'image': banner_ref,
                    'title': 'Plac Centralny w Nowej Hucie',
                    'description': 'Ikona architektury modernistycznej i zielonych alei.',
                    'action': 'Poznaj Nową Hutę', 'url': 'https://www.krakow.pl/',
                })
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'krakow', 'payload': krk,
                }, format='json').status_code, 200)
                krk_html = Client().get('/krakow').content.decode('utf-8')
                self.assertIn('Plac Centralny w Nowej Hucie', krk_html)
                self.assertIn(banner_url, krk_html)

                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'slides',
                    'payload': {'slides': [{'image': banner_ref, 'title': 'Kampania 2028', 'credit': 'PK'}]},
                }, format='json').status_code, 200)
                cand_web, _ = self._web_login('kandydat@demo.local')
                dash_html = cand_web.get('/pulpit').content.decode('utf-8')
                self.assertIn('Kampania 2028', dash_html)
                self.assertIn(banner_url, dash_html)

                prog_offer = Offer.objects.select_related('program').first()
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_program', 'program_id': prog_offer.program_id,
                    'description': prog_offer.program.description, 'source': prog_offer.program.source,
                    'image': banner_ref,
                }, format='json').status_code, 200)
                self.assertIn(banner_url, Client().get(f'/kierunki/{prog_offer.id}').content.decode('utf-8'))

                lect = {'radon_url': ed['lecturers']['repository']['url'], 'people': ed['lecturers']['people']}
                lect['people'][0]['photo'] = avatar_ref
                lect['people'][0]['avatar'] = 7
                self.assertEqual(admin.post('/api/action', {
                    'action': 'admin_update_editorial', 'section': 'lecturers', 'payload': lect,
                }, format='json').status_code, 200)
                self.assertEqual(Client().get('/api/lecturers').json()['people'][0]['photo_url'], avatar_url)
                self.assertTrue(AuditEvent.objects.filter(action='editorial.media_uploaded').exists())

    def test_kafka_producer_commit_safe_routing_and_rollback(self):
        from django.db import transaction
        from admissions import kafka_events, services
        captured = []
        kafka_events.set_test_sink(captured.append)
        try:
            # Weryfikacja deterministycznego kierowania zdarzeń na tematy Kafki
            self.assertEqual(kafka_events.topic_for_action('application.submitted'), 'pk.admissions.applications')
            self.assertEqual(kafka_events.topic_for_action('enrollment.oath'), 'pk.admissions.applications')
            self.assertEqual(kafka_events.topic_for_action('publication.created'), 'pk.admissions.rankings')
            self.assertEqual(kafka_events.topic_for_action('ranking.published'), 'pk.admissions.rankings')
            self.assertEqual(kafka_events.topic_for_action('housing.applied'), 'pk.admissions.housing')
            self.assertEqual(kafka_events.topic_for_action('editorial.updated'), 'pk.admissions.editorial')
            self.assertEqual(kafka_events.topic_for_action('account.staff_created'), 'pk.admissions.audit')

            # Wycofana transakcja NIE może wyemitować żadnego zdarzenia Kafki
            admin_user = User.objects.get(email='admin@demo.local')
            try:
                with transaction.atomic():
                    services.audit(admin_user, 'application.submitted', '999', test='rollback')
                    raise RuntimeError('simulate rollback')
            except RuntimeError:
                pass
            self.assertEqual(len(captured), 0)

            # Zatwierdzona akcja emituje kopertę zdarzenia zawierającą schema_version oraz klucz partycji,
            # przy jednoczesnym odcięciu pól PII z ładunku Kafka (zachowanych w admissions_auditevent).
            with self.captureOnCommitCallbacks(execute=True):
                services.audit(
                    admin_user, 'publication.created', '42',
                    round=1, email='jan@demo.local', reason='Prywatny opis', student_number='2027-001',
                )
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]['topic'], 'pk.admissions.rankings')
            self.assertEqual(captured[0]['schema_version'], '1.0')
            self.assertEqual(captured[0]['entity'], '42')
            self.assertEqual(captured[0]['source_service'], 'pk-admissions-core')
            self.assertEqual(captured[0]['payload'], {'round': 1})
            audit_row = AuditEvent.objects.get(pk=captured[0]['audit_id'])
            self.assertEqual(audit_row.details.get('reason'), 'Prywatny opis')
        finally:
            kafka_events.set_test_sink(None)

    def test_query_optimizations_htmx_context_and_single_record_lookups(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from admissions import services
        from web.helpers import catalog_offers, commission_dashboard_insights, single_application, user_applications

        comm, _ = self._web_login('komisja@demo.local')
        cand, _ = self._web_login('kandydat@demo.local')
        campaign = services.current_campaign()
        comm_user = User.objects.get(email='komisja@demo.local')
        cand_user = User.objects.get(email='kandydat@demo.local')

        # 1. Zagregowane w SQL metryki pulpitu są identyczne z pełną agregacją w Pythonie
        offers = catalog_offers(campaign)
        sql_insights = commission_dashboard_insights(campaign, offers)
        full_apps = user_applications(comm_user, campaign, include_preview=False)
        submitted = [a for a in full_apps if a['submitted_at'] is not None]
        self.assertEqual(sql_insights['applications'], len(submitted))
        self.assertEqual(sql_insights['candidates'], len({a['email'] for a in submitted}))
        self.assertEqual(sql_insights['pending'], sum(1 for a in submitted if a['status'] in ('submitted', 'correction')))
        self.assertEqual(sql_insights['confirmed'], sum(1 for a in submitted if a['status'] == 'confirmed'))

        # 2. Podgląd pojedynczego zgłoszenia i oferty ogranicza liczbę zapytań oraz egzekwuje izolację kandydata
        any_app = Application.objects.filter(offer__campaign=campaign).exclude(candidate=cand_user).first()
        self.assertIsNotNone(any_app)
        self.assertIsNone(single_application(cand_user, any_app.id))
        with CaptureQueriesContext(connection) as q_review:
            resp = comm.get(f'/komisja/weryfikacja/{any_app.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertLessEqual(len(q_review), 25)

        # 3. Fragmenty HTMX pomijają ciężkie zapytania context processora (baner synchronizacji i filtr kolejki)
        with CaptureQueriesContext(connection) as q_htmx:
            htmx_resp = comm.get('/komisja/weryfikacja?status=submitted', HTTP_HX_REQUEST='true')
        self.assertEqual(htmx_resp.status_code, 200)
        self.assertLessEqual(len(q_htmx), 12)
        with CaptureQueriesContext(connection) as q_sync:
            sync_resp = cand.get('/sync?rev=0&unread=0', HTTP_HX_REQUEST='true')
        self.assertEqual(sync_resp.status_code, 200)
        self.assertLessEqual(len(q_sync), 5)

    def test_single_save_button_unique_exams_toast_notifications_and_non_demo_step(self):
        """Weryfikuje: 1 przycisk zapisu profilu, zakaz duplikatów matury, powiadomienia toast /sync i krok etapu z realnym kandydatem."""
        from admissions.models import Notification
        client = Client()
        pesel = demo_pesel(992004)
        reg = client.post('/rejestracja', {
            'first_name': 'Marcin', 'last_name': 'Tester', 'email': 'marcin.real@example.com',
            'notification_email': '', 'password': 'VeryStrongPassword1!',
            'pesel': pesel, 'phone': '501502503',
            'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '', 'postal_code': '31-155',
        })
        self.assertEqual(reg.status_code, 201)
        real_user = User.objects.get(email='marcin.real@example.com')
        self.assertFalse(real_user.is_demo)

        # 1. Strona profilu ma dokładnie jeden przycisk „Zapisz profil” (brak duplikatów przycisków zapisu)
        prof_page = client.get('/profil')
        self.assertEqual(prof_page.status_code, 200)
        html = prof_page.content.decode('utf-8')
        self.assertEqual(html.count('Zapisz profil</button>'), 1)
        self.assertNotIn('value="save_and_locate"', html)

        # 2. Duplikat tego samego egzaminu (Rozszerzony + matematyka) zostaje odrzucony czytelnym błędem
        dup = client.post('/profil', {
            'op': 'save',
            'first_name': 'Marcin', 'last_name': 'Tester',
            'phone': '501502503', 'portfolio_url': '', 'notification_email': '',
            'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '', 'postal_code': '31-155',
            'diploma': '', 'average': '',
            'exam_level': ['extended', 'extended'],
            'exam_subject': ['matematyka', 'matematyka'],
            'exam_value': ['90', '95'],
        })
        self.assertEqual(dup.status_code, 200)
        self.assertContains(dup, 'został już wprowadzony')

        # Jednym przyciskiem „Zapisz profil” zapisuje się profil i automatycznie ustala współrzędne Geoportalu
        with patch('admissions.profiles.geocode', return_value=(Decimal('50.071458'), Decimal('19.944000'))):
            ok_save = client.post('/profil', {
                'op': 'save',
                'first_name': 'Marcin', 'last_name': 'Tester',
                'phone': '501502503', 'portfolio_url': '', 'notification_email': '',
                'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '', 'postal_code': '31-155',
                'diploma': '', 'average': '',
                'exam_level': ['basic', 'extended'],
                'exam_subject': ['matematyka', 'matematyka'],
                'exam_value': ['100', '100'],
            })
        self.assertEqual(ok_save.status_code, 302)
        self.assertIsNotNone(Residence.objects.get(user=real_user).latitude)
        self.assertEqual(real_user.exam_results.count(), 2)

        # 3. /sync dostarcza dane powiadomienia toast i aktualizuje bazowe rev/unread bez żółtego paska „Odśwież teraz”
        Notification.objects.create(user=real_user, title='Wyniki tury 1', message='Informatyka: Zakwalifikowany.')
        sync_resp = client.get('/sync?rev=0&unread=0', HTTP_HX_REQUEST='true')
        self.assertEqual(sync_resp.status_code, 200)
        self.assertContains(sync_resp, 'data-sync-new-unread="1"')
        self.assertContains(sync_resp, 'Wyniki tury 1')
        self.assertNotContains(sync_resp, 'Zakończ bieżącą edycję')

        # 4. Przejście etapu („Wykonaj następny etap”) z realnym kandydatem: blokuje dopóki zgłoszenie czeka na ocenę,
        # a po ręcznym zatwierdzeniu pozwala przejść do kolejnego etapu i publikuje wyniki bez auto-potwierdzania konta spoza demo.
        campaign = services.current_campaign()
        offer = Offer.objects.filter(campaign=campaign, degree='I', program__name='Informatyka', mode='S').first()
        self.assertIsNotNone(offer)
        self.assertEqual(client.post('/profil/zdjecie', {'file': SimpleUploadedFile('p.png', _png_bytes(240, 240, (20, 60, 120)), content_type='image/png')}).status_code, 302)
        self.assertEqual(client.post('/profil/dokument', {'kind': 'education', 'file': SimpleUploadedFile('matura.pdf', _pdf_bytes(), content_type='application/pdf')}).status_code, 302)
        app = services.create_application(real_user, offer.id)
        client.post(f'/zgloszenia/{app.id}', {'op': 'upload_fee', 'file': SimpleUploadedFile('oplata.pdf', _pdf_bytes(), content_type='application/pdf')})
        services.submit(real_user, app.id)

        admin = self._api_admin()
        blocked = admin.post('/api/action', {'action': 'demo_scenario', 'campaign_id': campaign.id, 'scenario': 'step'}, format='json')
        self.assertEqual(blocked.status_code, 400)
        self.assertIn('Marcin Tester', str(blocked.data))

        # Po ręcznym zatwierdzeniu zgłoszenia przez komisję scenariusz przechodzi dalej i publikuje listę z realnym kandydatem
        commission = User.objects.get(email='komisja@demo.local')
        services.review(commission, app.id, {'decision': 'verify', 'payment_matches': True, 'photo_approved': True})
        step_ok = admin.post('/api/action', {'action': 'demo_scenario', 'campaign_id': campaign.id, 'scenario': 'step'}, format='json')
        self.assertEqual(step_ok.status_code, 200)
        app.refresh_from_db()
        self.assertEqual(app.status, 'qualified')
        self.assertTrue(Notification.objects.filter(user=real_user, title='Opublikowano wyniki').exists())

    def test_audit_package_1_and_2_hardening_and_ux(self):
        """Weryfikuje EXIF Pillow, walidację dyplomu PG/II, zachowanie portfolio_url, blokadę draft, idempotentny submit, stale Bearer i ScoreCard."""
        from PIL import Image
        # 1. EXIF zostaje w 100% usunięty ze zdjęcia kandydata przez Pillow (N03)
        cand_web, _ = self._web_login('kandydat@demo.local')
        img = Image.new('RGB', (240, 240), (30, 80, 140))
        exif = img.getexif()
        exif[271] = 'SecretCameraMake'
        exif[272] = 'SecretCameraModel'
        buf = BytesIO()
        img.save(buf, format='JPEG', exif=exif.tobytes())
        up = cand_web.post('/profil/zdjecie', {'file': SimpleUploadedFile('exif_test.jpg', buf.getvalue(), content_type='image/jpeg')})
        self.assertEqual(up.status_code, 302)
        latest_photo = ProfilePhoto.objects.filter(user__email='kandydat@demo.local').order_by('-version').first()
        with latest_photo.file.open('rb') as stream:
            with Image.open(stream) as saved_img:
                self.assertEqual(len(saved_img.getexif()), 0)

        # 2. Walidacja tytułu dyplomu odrzuca tytuły średnie („technik”, „matura”, „technik inżynierii”) i akceptuje „inż”
        for bad_title in ('technik informatyk', 'matura', 'technik inżynierii'):
            bad_diploma = cand_web.post('/profil', {
                'op': 'save', 'first_name': 'Anna', 'last_name': 'Nowak',
                'phone': '500600700', 'portfolio_url': 'https://github.com/anna-profile', 'notification_email': '',
                'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '', 'postal_code': '31-155',
                'diploma': bad_title, 'average': '4.50',
            })
            self.assertEqual(bad_diploma.status_code, 200)
            self.assertContains(bad_diploma, 'co najmniej I stopnia')
        ok_diploma = cand_web.post('/profil', {
            'op': 'save', 'first_name': 'Anna', 'last_name': 'Nowak',
            'phone': '500600700', 'portfolio_url': 'https://github.com/anna-profile', 'notification_email': '',
            'city': 'Kraków', 'street': 'Warszawska', 'building': '24', 'apartment': '', 'postal_code': '31-155',
            'diploma': 'inż', 'average': '4.50',
            'exam_level': ['basic', 'extended', 'extended'],
            'exam_subject': ['matematyka', 'matematyka', 'informatyka'],
            'exam_value': ['90', '80', '85'],
        })
        self.assertEqual(ok_diploma.status_code, 302)

        # 3. Indywidualny portfolio_url zgłoszenia nie jest nadpisywany linkiem z profilu + blokada draft dla komisji + idempotentny podwójny submit
        anna = User.objects.get(email='kandydat@demo.local')
        CandidateContact.objects.filter(user=anna).update(portfolio_url='https://github.com/anna-profile')
        port_offer = Offer.objects.filter(campaign=services.current_campaign(), degree='I', portfolio_required=True).exclude(applications__candidate=anna).first()
        self.assertIsNotNone(port_offer)
        draft_app = services.create_application(anna, port_offer.id)
        fee_doc = api_views.save_application_document_upload(anna, draft_app.id, 'fee', SimpleUploadedFile('fee.pdf', _pdf_bytes(), content_type='application/pdf'))
        api_views.save_profile_document_upload(anna, 'portfolio', SimpleUploadedFile('portfolio.pdf', _pdf_bytes(), content_type='application/pdf'))
        api_views.save_profile_document_upload(anna, 'bonus', SimpleUploadedFile('bonus.pdf', _pdf_bytes(), content_type='application/pdf'))
        comm_web, _ = self._web_login('komisja@demo.local')
        self.assertEqual(comm_web.get(f'/komisja/weryfikacja/{draft_app.id}').status_code, 403)
        self.assertEqual(comm_web.get(f'/komisja/korekta/{draft_app.id}').status_code, 403)
        self.assertEqual(comm_web.get(f'/pliki/dokument/{fee_doc.id}').status_code, 403)
        self.assertNotContains(comm_web.get('/komisja/weryfikacja?status=draft'), f'/komisja/weryfikacja/{draft_app.id}')

        # Pierwsze i drugie (idempotentne) złożenie przez portal webowy zachowuje indywidualny link portfolio
        sub1 = cand_web.post(f'/zgloszenia/{draft_app.id}', {
            'op': 'submit', 'portfolio_url': 'https://github.com/anna-arch-custom', 'bonus_claimed': 'on',
        })
        self.assertEqual(sub1.status_code, 302)
        draft_app.refresh_from_db()
        self.assertEqual(draft_app.status, 'submitted')
        self.assertEqual(draft_app.portfolio_url, 'https://github.com/anna-arch-custom')
        sub2 = cand_web.post(f'/zgloszenia/{draft_app.id}', {
            'op': 'submit', 'portfolio_url': 'https://github.com/anna-arch-custom', 'bonus_claimed': 'on',
        }, follow=True)
        self.assertEqual(sub2.status_code, 200)
        self.assertContains(sub2, 'Zgłoszenie zostało złożone')

        # Webowy ScoreCard pokazuje rozbicie składników (M / P1 / P2 / D) i zapisany link portfolio po złożeniu
        detail = cand_web.get(f'/zgloszenia/{draft_app.id}')
        self.assertContains(detail, 'M (matematyka podst.)')
        self.assertContains(detail, 'Premia D')
        self.assertContains(detail, 'https://github.com/anna-arch-custom')
        # Widok weryfikacji komisji wyświetla tytuły katalogu premii D
        review_page = comm_web.get(f'/komisja/weryfikacja/{draft_app.id}')
        self.assertEqual(review_page.status_code, 200)
        self.assertContains(review_page, '30 pkt — Laureat etapu wojewódzkiego')

        # 4. Wszystkie publiczne trasy AllowAny akceptują żądanie nawet ze starym nagłówkiem Authorization: Bearer
        stale_api = APIClient()
        stale_api.credentials(HTTP_AUTHORIZATION='Bearer stale-expired-token-123')
        for public_path in ('/api/health', '/api/catalog', '/api/thresholds', '/api/lecturers', '/api/editorial'):
            self.assertEqual(stale_api.get(public_path).status_code, 200, public_path)
        self.assertEqual(stale_api.post('/api/login', {'email': 'admin@demo.local', 'password': self.demo_pw}, format='json').status_code, 200)

        # 5. Menu gościa ma działający Harmonogram (200), a strona logowania informuje o aplikacji desktopowej
        guest = Client()
        self.assertContains(guest.get('/odkryj'), '/harmonogram')
        self.assertEqual(guest.get('/harmonogram').status_code, 200)
        self.assertContains(guest.get('/logowanie'), 'aplikacji desktopowej')
