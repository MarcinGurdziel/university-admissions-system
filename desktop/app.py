"""Główne okno aplikacji desktopowej Rekrutacja PK, nawigacja oraz zarządzanie sesją użytkownika.

Plik spina cały interfejs okienkowy (PySide6) w jeden spójny panel administratora:
wyświetla ekran logowania, pasek boczny, górny pasek z czasem naboru oraz stos podstron.
Łączy ze sobą moduły podstron (m.in. pages, flows, discover, housing_ui, profile_forms),
komunikuje się z serwerem przez klienta HTTP (client.py) i pilnuje bieżącej synchronizacji stanu.
"""
from datetime import datetime
from html import escape
from pathlib import Path
import json
import os
import tempfile
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QPixmap, QIcon, QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QMenu, QWidget, QFrame, QLabel, QLineEdit,
    QDialog, QMessageBox, QFileDialog, QStackedWidget)
from admissions.campus import WELCOME_NOTIFICATION, WELCOME_OATH_INSTRUCTION
from admissions.version import VERSION
from .client import asynchronously
from .widgets import *
from .visuals import FacultyRibbon, FacultyHeader, status_chip
from portable import ROOT, DATA
from .pages import DEGREES, WorkspacePages, date
from .page_transition import PageTransition
from .theme import apply_window_theme
from .flows import WorkflowPages
from .discover import DiscoveryPages
from .housing_ui import HousingPages
from .profile_forms import ProfilePages


class FormDialog(QDialog):
    """Bazowe okno dialogowe formularza używane w całej aplikacji desktopowej.

    Zapewnia spójny nagłówek (opcjonalnie w barwach wydziału), przewijaną treść,
    baner ostrzegający o zmianie stanu na serwerze oraz dolny pasek przycisków akcji.
    """

    def __init__(self, parent, title, subtitle='', width=660, accent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        screen = parent.screen()
        if screen:
            self.setMaximumHeight(min(850, screen.availableGeometry().height() - 72))
        self.resize(width, 450)
        outer = box(self, margins=24, spacing=16)
        if accent:
            outer.addWidget(FacultyHeader(title, subtitle, accent))
        else:
            outer.addWidget(label(title, 24, bold=True, wrap=True))
            if subtitle:
                outer.addWidget(label(subtitle, 13, MUTED, wrap=True))
        self.sync_banner = label('Stan naboru zmienił się na serwerze. Odśwież widok przed zapisem.', 12, '#996020', True, True)
        self.sync_banner.hide()
        outer.addWidget(self.sync_banner)
        self.scroll, self.body, self.form = scroll_page()
        self.form.setContentsMargins(0, 0, 8, 0)
        self.form.setAlignment(Qt.AlignmentFlag.AlignTop)
        outer.addWidget(self.scroll, 1)
        self.actions = box(horizontal=True, spacing=8)
        outer.addLayout(self.actions)
        self.buttons = box(horizontal=True)
        self.buttons.addStretch()
        self.close_button = button('Zamknij', self.reject, secondary=True)
        self.buttons.addWidget(self.close_button)
        outer.addLayout(self.buttons)


class MainWindow(WorkflowPages, DiscoveryPages, WorkspacePages, ProfilePages, HousingPages, QMainWindow):
    """Główne okno aplikacji desktopowej łączące wszystkie podstrony i cykl życia sesji.

    Składa widoki robocze, ofertę studiów, okna procesowe oraz panele kompatybilności
    z miksinów i koordynuje wywołania do API, motywy kolorystyczne oraz tunel HTTPS.
    """

    def __init__(self, client, demo_password='', on_close=None, connection_info=None):
        super().__init__()
        self.client = client
        self.demo_password = demo_password
        self.on_close_callback = on_close
        self.data = {}
        self.offers = []
        self.threshold_rows = []
        self.editorial = {}
        self.tasks = []
        self.current = 'dashboard'
        self.busy = False
        self.filters = {}
        self.campaign_id = None
        self.cms_edit_mode = False
        self.photo_cache = {}
        self.sync_busy = False
        self.sync_revision = None
        self._shell_signature = None
        self.clock_chip = None
        self.connection_info = connection_info
        self.tunnel = None
        self.public_url = ''
        self.fixed_public_url = ''
        self.theme = 'light'
        self._light_palette = QApplication.palette()
        self.setWindowTitle('Rekrutacja PK')
        self.setWindowIcon(QIcon(str(ROOT / 'assets' / 'pk.ico')))
        self.resize(1360, 860)
        self.setMinimumSize(1024, 660)
        self.setStyleSheet(STYLE)
        self.statusBar().hide()
        self.login_screen()
        QShortcut(QKeySequence('F5'), self, activated=self.refresh)
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self.poll_server)
        self.sync_timer.start(5000)
        # Wstępne wczytanie warstw map offline w tle, aby uniknąć opóźnienia przy pierwszym otwarciu zakładki.
        def prewarm_maps():
            from .overview_map import feature_layers
            from .campus_map import estate_features
            feature_layers('krakow-osm.json')
            estate_features()
        self.tasks.append(asynchronously(prewarm_maps, lambda _: None, lambda _: None))

    def editorial_data(self):
        """Zwraca bieżące treści redakcyjne portalu pobrane z serwera lub zestaw domyślny."""
        if self.editorial:
            return self.editorial
        from admissions.content import default_editorial_data
        return default_editorial_data()

    def _compute_shell_signature(self):
        """Wyznacza sygnaturę struktury powłoki (rola, konto, edycje, nieodczytane), by unikać zbędnego przebudowywania paska bocznego."""
        user = self.data.get('user') or {}
        camp = self.data.get('campaign') or {}
        camps = tuple((c['id'], c['name'], c['closed']) for c in (self.data.get('campaigns') or []))
        return (self.role, user.get('email', ''), camp.get('id'), camps, self.data.get('unread_notifications', 0))

    def run(self, function, done, status='Zapisywanie…'):
        """Uruchamia operację sieciową w tle, aby okno aplikacji nie zacinało się podczas czekania na serwer.

        Blokuje równoległe kliknięcia (flaga busy), pokazuje kursor oczekiwania
        oraz automatycznie wylogowuje sesję, jeśli serwer unieważnił token dostępu.
        """
        # Zabezpieczenie przed nakładaniem się dwóch zapisów lub kliknięć naraz.
        if self.busy:
            self.statusBar().showMessage('Trwa poprzednia operacja — poczekaj chwilę…', 2500)
            return
        self.busy = True
        self.statusBar().showMessage(status)
        if QApplication.instance() is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        def restore_cursor():
            if QApplication.instance() is not None and QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        def finish(value):
            self.busy = False
            restore_cursor()
            self.statusBar().showMessage('Połączono z serwerem rekrutacji', 5000)
            done(value)
        def fail(error):
            self.busy = False
            restore_cursor()
            self.statusBar().showMessage('Operacja nie została zakończona.', 8000)
            QMessageBox.warning(self, 'Sprawdź dane', error)
            if not self.client.token and self.data:
                self.reset_session()
        task = asynchronously(function, finish, fail)
        self.tasks.append(task)
        # QRunnable jest zarządzany przez pulę wątków; zachowujemy ograniczoną listę referencji Pythona.
        self.tasks = self.tasks[-20:]

    def mutate(self, data, dialog=None, done=None):
        """Wysyła mutację stanu do punktu końcowego /action i po sukcesie odświeża widok roboczy."""
        def finished(result):
            if dialog:
                dialog.accept()
            if done:
                done(result)
            self.refresh()
        self.run(lambda: self.client.request('/action', data), finished)

    def apply_account_theme(self, theme):
        """Przełącza motyw wizualny okna (jasny lub ciemny) zgodnie z ustawieniem konta."""
        theme = 'dark' if theme == 'dark' else 'light'
        if theme == self.theme:
            return
        self.theme = theme
        # Przerywamy ewentualną animację przejścia strony, aby nie utrwaliła starej palety kolorów.
        if hasattr(self, 'page_transition') and isValid(self.page_transition):
            self.page_transition.finish()
        apply_window_theme(self, theme, STYLE, self._light_palette)

    def appearance_dialog(self):
        """Otwiera okno wyboru motywu (jasny/ciemny) i zapisuje preferencję na koncie w serwerze."""
        dialog = FormDialog(self, 'Wygląd', 'Wybrany motyw będzie używany po zalogowaniu na Twoje konto.', width=475)
        dialog.form.addWidget(label('Motyw interfejsu', 13, bold=True))
        picker = combo([('Jasny', 'light'), ('Ciemny', 'dark')], 'Motyw interfejsu')
        picker.setCurrentIndex(picker.findData(self.theme))
        dialog.form.addWidget(picker)

        def save():
            theme = picker.currentData()
            if theme == self.theme:
                dialog.accept()
                return

            def saved(result):
                self.data['user']['theme'] = result['theme']
                dialog.accept()
                self.apply_account_theme(result['theme'])

            self.run(lambda: self.client.request('/action', {'action': 'set_theme', 'theme': theme}),
                     saved, 'Zapisywanie motywu…')

        dialog.buttons.addWidget(button('Zapisz motyw', save))
        dialog.resize(475, 270)
        dialog.exec()

    def operation_status(self):
        """Tworzy etykietę prezentującą bieżący komunikat z paska stanu (np. trwa zapisywanie)."""
        status = label(self.statusBar().currentMessage(), 11, MUTED, wrap=True)
        status.setAccessibleName('Stan operacji')
        self.statusBar().messageChanged.connect(status.setText)
        return status

    def portal_url(self):
        """Wyznacza aktualny adres portalu webowego (tunel HTTPS, stały adres lub lokalny serwer)."""
        # Priorytet: aktywny tunel Cloudflare -> stały link HTTPS -> adres z trybu uruchomienia.
        if self.public_url and self.tunnel and self.tunnel.running:
            return self.public_url
        if self.fixed_public_url:
            return self.fixed_public_url
        info = self.connection_info or {}
        mode = info.get('mode')
        if mode == 'client' and info.get('url'):
            return info['url'].removesuffix('/api')
        if mode == 'host' and info.get('port'):
            return f"https://127.0.0.1:{info['port']}"
        if mode == 'local' and info.get('port'):
            return f"http://127.0.0.1:{info['port']}"
        return self.client.base_url.removesuffix('/api')

    def open_web_portal(self):
        """Otwiera adres portalu webowego w domyślnej przeglądarce internetowej użytkownika."""
        QDesktopServices.openUrl(QUrl(self.portal_url()))

    def about(self):
        """Wyświetla okno „O aplikacji” z numerem wersji, autorami i informacją o danych demonstracyjnych."""
        details = FormDialog(self, 'O aplikacji', f'Rekrutacja PK · wersja {VERSION}', width=490)
        details.form.addWidget(label('© Piotr Grodny i Marcin Gurdziel', 19, NAVY, True, True))
        details.form.addWidget(label('Rok akademicki 2026/2027 · semestr zimowy', 14, MUTED, wrap=True))
        details.form.addWidget(label('Projekt akademicki z przykładowymi danymi i terminami.', 13, MUTED, wrap=True))
        details.resize(490, 250)
        details.exec()

    def login_screen(self):
        """Buduje i wyświetla ekran logowania administratora z opcjonalnym kodem 2FA oraz skrótem do portalu webowego."""
        self.current = 'login'
        root = QWidget()
        root.setObjectName('root')
        outer = box(root, horizontal=True, margins=26, spacing=0)
        intro = QFrame()
        intro.setObjectName('hero')
        left = box(intro, margins=36, spacing=16)
        symbol = QLabel()
        symbol.setPixmap(QPixmap(str(ROOT / 'assets' / 'pk.png')).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        symbol.setStyleSheet('background: white; padding: 10px; border-radius: 14px;')
        symbol.setFixedSize(86, 86)
        symbol.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(symbol)
        left.addWidget(label('POLITECHNIKA KRAKOWSKA', 12, '#BBD0E9', True))
        left.addWidget(FacultyRibbon(10))
        left.addStretch()
        left.addWidget(label('Panel zarządzania\nrekrutacją PK.', 36, '#FFFFFF', True, True))
        left.addWidget(label('Konfiguruj ofertę, edytuj treści portalu webowego, udostępniaj tunel HTTPS i nadzoruj przebieg naboru.', 15, '#C6D9EE', wrap=True))
        left.addWidget(Journey(['Uruchom serwer', 'Zarządzaj ofertą i treściami', 'Nadzoruj nabór'], 0, True))
        left.addStretch()
        authors = button('© O aplikacji', self.about)
        authors.setStyleSheet('QPushButton { background:transparent; border-color:#7595B7; color:white; text-align:left; }')
        left.addWidget(authors, alignment=Qt.AlignmentFlag.AlignLeft)
        outer.addWidget(intro, 6)
        form_scroll, form_panel, right = scroll_page()
        right.setContentsMargins(40, 20, 40, 20)
        right.setSpacing(10)
        right.addStretch()
        right.addWidget(chip('PANEL ADMINISTRATORA · DESKTOP'))
        right.addWidget(label('Dobrze Cię widzieć', 28, bold=True))
        right.addWidget(label('Aplikacja desktopowa służy administratorom. Kandydaci, goście i komisja korzystają z portalu webowego w przeglądarce.', 13, MUTED, wrap=True))
        email = field(right, 'Adres e-mail administratora', placeholder='admin@demo.local')
        password = field(right, 'Hasło', secret=True)
        code_box = QWidget()
        code_layout = box(code_box, spacing=4)
        code = field(code_layout, 'Kod dwuetapowy (6 cyfr)', placeholder='6 cyfr z aplikacji uwierzytelniającej')
        code.setMaxLength(6)
        code_box.hide()
        toggle_2fa = button('+ Używam weryfikacji dwuetapowej (2FA)', secondary=True)
        toggle_2fa.setStyleSheet('QPushButton { background:transparent; border:none; color:#003571; text-align:left; padding:2px 0; font-size:12px; } QPushButton:hover { text-decoration:underline; }')
        def flip_2fa():
            vis = not code_box.isVisible()
            code_box.setVisible(vis)
            toggle_2fa.setText('− Ukryj pole kodu 2FA' if vis else '+ Używam weryfikacji dwuetapowej (2FA)')
            if vis:
                code.setFocus()
        toggle_2fa.clicked.connect(flip_2fa)
        right.addWidget(toggle_2fa, alignment=Qt.AlignmentFlag.AlignLeft)
        right.addWidget(code_box)
        def perform():
            # Flaga desktop_admin_only informuje serwer, że z tej aplikacji może zalogować się wyłącznie administrator.
            payload = {'email': email.text(), 'password': password.text(), 'code': code.text(), 'desktop_admin_only': True}
            self.run(lambda: self.client.request('/login', payload), self.logged_in, 'Logowanie…')
        right.addWidget(button('Zaloguj się jako administrator  →', perform))
        password.returnPressed.connect(perform)
        code.returnPressed.connect(perform)
        right.addWidget(button('Odzyskaj dostęp kodem odzyskiwania', self.recovery, secondary=True))
        right.addSpacing(6)
        demo_label = label('KONTO PRZYKŁADOWE', 10, MUTED, True)
        demo_label.setVisible(bool(self.demo_password))
        right.addWidget(demo_label)
        demo = combo([('Wybierz konto…', ''), ('Administrator (konto demo)', 'admin')], 'Konto przykładowe')
        def choose_demo():
            if demo.currentData():
                email.setText(demo.currentData() + '@demo.local')
                password.setText(self.demo_password)
                code.clear()
        demo.currentIndexChanged.connect(choose_demo)
        right.addWidget(demo)
        demo.setVisible(bool(self.demo_password))
        portal_btn = button('Otwórz portal webowy (przeglądarka)', self.open_web_portal, secondary=True)
        portal_btn.setIcon(line_icon('external', NAVY))
        right.addWidget(portal_btn)
        right.addWidget(label('Projekt akademicki. Dane i terminy w kontach przykładowych są fikcyjne.', 11, MUTED, wrap=True))
        right.addWidget(self.operation_status())
        right.addStretch()
        outer.addWidget(form_scroll, 5)
        self.setCentralWidget(root)

    def logged_in(self, result):
        """Finalizuje logowanie: weryfikuje rolę administratora, zapisuje token sesji i wczytuje pulpit."""
        user_info = result.get('user') or {}
        # Dodatkowa kontrola po stronie interfejsu: kandydaci i komisja pracują wyłącznie w przeglądarce.
        if user_info.get('role') and user_info['role'] != 'admin':
            QMessageBox.information(
                self, 'Portal webowy',
                'Aplikacja desktopowa jest przeznaczona wyłącznie dla administratorów. '
                'Kandydaci i komisja rekrutacyjna pracują w portalu webowym w przeglądarce.'
            )
            return
        self.client.token = result['token']
        self.apply_account_theme(user_info.get('theme'))
        if result.get('recovery_code'):
            self.show_recovery(result['recovery_code'])
        self.current = 'dashboard'
        self.refresh()

    def show_recovery(self, code):
        """Wyświetla jednorazowy kod odzyskiwania konta z wygodnym przyciskiem kopiowania do schowka."""
        dialog = FormDialog(self, 'Zapisz kod odzyskiwania', 'Ten jednorazowy kod pozwoli odzyskać konto bez poczty i wyłączyć utracone uwierzytelnianie dwuetapowe.')
        entry = field(dialog.form, 'Kod odzyskiwania', code)
        entry.setReadOnly(True)
        dialog.form.addWidget(copy_button('Kopiuj kod', code))
        dialog.form.addWidget(label('Zachowaj go poza aplikacją. Kolejne odzyskanie dostępu utworzy nowy kod.', 13, MUTED, wrap=True))
        dialog.exec()

    def recovery(self):
        """Otwiera formularz odzyskiwania dostępu do konta za pomocą zapisanego kodu odzyskiwania."""
        d = FormDialog(self, 'Odzyskaj dostęp', 'Podaj kod zapisany przy rejestracji lub włączeniu weryfikacji dwuetapowej.')
        inputs = {k: field(d.form, title, secret=k == 'password') for k, title in
                  [('email', 'Adres e-mail'), ('recovery_code', 'Kod odzyskiwania'), ('password', 'Nowe hasło') ]}
        def recover():
            def done(result):
                d.accept()
                self.show_recovery(result['recovery_code'])
            self.run(lambda: self.client.request('/recover', {k: v.text() for k, v in inputs.items()}), done)
        d.buttons.addWidget(button('Zmień hasło', recover))
        d.exec()

    def guest(self):
        """Przełącza aplikację w tryb podglądu gościa (używany głównie w testach interfejsu)."""
        self.current = 'discover'
        self.data = {'user': {'role': 'guest', 'first_name': 'Gość', 'last_name': '', 'email': '', 'role_label': 'Gość'}, 'applications': [], 'notifications': []}
        self.refresh()


    @property
    def role(self):
        """Zwraca rolę aktualnie zalogowanego użytkownika (np. admin, commission, candidate lub guest)."""
        return self.data.get('user', {}).get('role', 'guest')

    def shell(self):
        """Buduje główną powłokę aplikacji: boczne menu nawigacyjne, górny pasek stanu oraz stos stron."""
        root = QWidget()
        root.setObjectName('root')
        layout = box(root, horizontal=True, spacing=0)
        sidebar = QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(234)
        nav = box(sidebar, margins=16, spacing=5)
        brand = box(horizontal=True, spacing=12)
        icon = QLabel()
        icon.setPixmap(QPixmap(str(ROOT / 'assets' / 'pk.png')).scaled(36, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        icon.setStyleSheet('background:white; border-radius:7px; padding:7px;')
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(58, 58)
        brand.addWidget(icon)
        brand.addWidget(label('Rekrutacja PK\nPanel rekrutacyjny', 13, 'white', True))
        nav.addLayout(brand)
        nav.addSpacing(10)
        if self.role in ['commission', 'admin']:
            staff_entries = [('dashboard', 'Pulpit'), ('review', 'Weryfikacja zgłoszeń'), ('catalog', 'Kierunki i listy'),
                             ('ranking', 'Ranking na żywo'), ('timeline', 'Harmonogram'),
                             ('thresholds', 'Progi rekrutacyjne'), ('housing', 'Akademiki')]
            if self.role == 'admin':
                staff_entries.append(('admin', 'Administracja'))
                sections = [
                    ('PANEL ADMINISTRACJI', staff_entries),
                    ('TREŚCI PORTALU', [
                        ('discover', 'Odkryj PK'), ('lecturers', 'Poznaj wykładowców'),
                        ('campus', 'Życie na PK'), ('krakow', 'Poznaj Kraków'),
                    ]),
                ]
            else:
                staff_entries.append(('lecturers', 'Poznaj wykładowców'))
                sections = [('PANEL KOMISJI', staff_entries)]
        elif self.role == 'guest':
            sections = [('DLA KANDYDATÓW', [
                ('discover', 'Odkryj PK'), ('catalog', 'Kierunki studiów'), ('campus', 'Życie na PK'),
                ('lecturers', 'Poznaj wykładowców'), ('krakow', 'Poznaj Kraków'), ('thresholds', 'Progi rekrutacyjne'),
            ])]
        else:
            sections = [
                ('REKRUTACJA', [
                    ('dashboard', 'Pulpit'), ('catalog', 'Kierunki studiów'), ('applications', 'Moje zgłoszenia'),
                    ('timeline', 'Harmonogram'), ('thresholds', 'Progi rekrutacyjne'),
                    ('profile', 'Mój profil'), ('housing', 'Akademiki'), ('notifications', 'Powiadomienia'),
                ]),
                ('POZNAJ UCZELNIĘ', [
                    ('discover', 'Odkryj PK'), ('lecturers', 'Poznaj wykładowców'),
                    ('campus', 'Życie na PK'), ('krakow', 'Poznaj Kraków'),
                ]),
            ]
        self.nav_buttons = {}
        menu_host = QWidget()
        menu_host.setObjectName('navigation-menu')
        menu = box(menu_host, margins=0, spacing=3)
        for sec_idx, (sec_title, entries) in enumerate(sections):
            if sec_idx > 0:
                menu.addSpacing(8)
            sec_lbl = label(sec_title, 10, '#90AAC8', True)
            sec_lbl.setContentsMargins(8, 4, 0, 2)
            menu.addWidget(sec_lbl)
            for key, title in entries:
                unread = self.data.get('unread_notifications', 0) if key == 'notifications' else 0
                btn = NavigationButton(key, title, lambda checked=False, k=key: self.navigate(k), unread)
                btn.setProperty('active', self.current == key)
                self.nav_buttons[key] = btn
                menu.addWidget(btn)
        menu.addStretch()
        menu_scroll = QScrollArea()
        menu_scroll.setObjectName('navigation-scroll')
        menu_scroll.viewport().setObjectName('navigation-viewport')
        menu_scroll.setWidgetResizable(True)
        menu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        menu_scroll.setWidget(menu_host)
        nav.addWidget(menu_scroll, 1)
        about_small = button(f'© O aplikacji · v{VERSION}', self.about)
        about_small.setStyleSheet('QPushButton { background:transparent; border:none; color:#9BB4D0; text-align:left; padding:5px 8px; font-size:11px; font-weight:400; } QPushButton:hover { color:white; background:#133E6D; }')
        nav.addWidget(about_small)
        layout.addWidget(sidebar)

        right = QWidget()
        body = box(right, spacing=0)
        topbar = QFrame()
        topbar.setObjectName('topbar')
        top = box(topbar, horizontal=True, margins=0, spacing=10)
        top.setContentsMargins(18, 7, 18, 7)
        self.clock_chip = None
        if 'campaign' in self.data:
            self.clock_chip = chip('Czas naboru: ' + date(self.data['campaign']['now']), NAVY, '#F0F5FC')
            top.addWidget(self.clock_chip)
        campaigns = self.data.get('campaigns') or []
        if len(campaigns) > 1 and self.role != 'guest':
            editions = combo([(c['name'].removesuffix(' • demonstracja') + (' • archiwum' if c['closed'] else ''), c['id'])
                              for c in campaigns], 'Edycja naboru')
            editions.setMaximumWidth(270)
            editions.setCurrentIndex(max(0, editions.findData(self.data['campaign']['id'])))
            def change_edition():
                selected = editions.currentData()
                self.campaign_id = None if selected == campaigns[0]['id'] else selected
                self.filters = {}
                self.refresh()
            editions.currentIndexChanged.connect(change_edition)
            top.addWidget(editions)
        operation = self.operation_status()
        operation.setWordWrap(False)
        top.addWidget(operation)
        top.addStretch()

        user = self.data['user']
        full_name = f"{user['first_name']} {user['last_name']}".strip() or 'Gość'
        if self.role != 'guest':
            account_btn = button(f"{full_name}  ", secondary=True)
            account_btn.setAccessibleName(f"Konto: {full_name} ({user['role_label']})")
            account_menu = QMenu(account_btn)
            header_act = QAction(f"{full_name} · {user['role_label']}", account_menu)
            header_act.setEnabled(False)
            account_menu.addAction(header_act)
            account_menu.addSeparator()
            appearance_act = QAction('Wygląd…', account_menu)
            appearance_act.triggered.connect(self.appearance_dialog)
            account_menu.addAction(appearance_act)
            sec_act = QAction('Bezpieczeństwo (2FA)', account_menu)
            sec_act.triggered.connect(self.security)
            account_menu.addAction(sec_act)
            ref_act = QAction('Odśwież widok (F5)', account_menu)
            ref_act.triggered.connect(self.refresh)
            account_menu.addAction(ref_act)
            about_act = QAction('O aplikacji', account_menu)
            about_act.triggered.connect(self.about)
            account_menu.addAction(about_act)
            account_menu.addSeparator()
            out_act = QAction('← Wyloguj się', account_menu)
            out_act.triggered.connect(self.logout)
            account_menu.addAction(out_act)
            account_btn.setMenu(account_menu)
            top.addWidget(account_btn)
        else:
            top.addWidget(button('← Logowanie', self.logout, secondary=True))
        body.addWidget(topbar)
        self.sync_notice = label('', 12, '#8A550B', True, True)
        self.sync_notice.setContentsMargins(24, 5, 24, 5)
        self.sync_notice.hide()
        body.addWidget(self.sync_notice)
        self.pages = QStackedWidget()
        self.page_transition = PageTransition(self.pages)
        body.addWidget(self.pages, 1)
        layout.addWidget(right, 1)
        self.setCentralWidget(root)
        self._shell_signature = self._compute_shell_signature()
        self.navigate(self.current)

    def navigate(self, key, *, animate_override=None):
        """Przełącza aktywną podstronę w QStackedWidget, opcjonalnie z płynnym przejściem PageTransition."""
        previous = self.pages.currentWidget()
        animate = (previous is not None and self.pages.isVisible() and key != self.current
                   and os.environ.get('PK_REDUCE_MOTION') != '1')
        if animate_override is not None:
            animate = bool(animate_override) and previous is not None and self.pages.isVisible()
        if animate:
            self.page_transition.cover(previous)
        else:
            self.page_transition.finish()
        self.current = key
        for name, btn in self.nav_buttons.items():
            btn.setProperty('active', name == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.page, self.page_body, self.content = scroll_page()
        handler = getattr(self, 'page_' + key, self.page_dashboard)
        handler()
        self.pages.addWidget(self.page)
        self.pages.setCurrentWidget(self.page)
        if previous is not None:
            self.pages.removeWidget(previous)
            previous.deleteLater()
        if animate:
            self.page_transition.raise_()
            self.page_transition.reveal(self.page)

    def title(self, title, description='', trailing=None):
        """Dodaje u góry aktywnej podstrony spójny nagłówek z opisem oraz opcjonalnym przyciskiem po prawej."""
        row = box(horizontal=True, spacing=12)
        left = box(spacing=2)
        left.addWidget(label(title, 22, NAVY, True))
        if description:
            left.addWidget(label(description, 12, MUTED, wrap=True))
        row.addLayout(left, 1)
        if trailing is not None:
            if hasattr(trailing, 'addWidget'):
                row.addLayout(trailing)
            else:
                row.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)
        self.content.addLayout(row)





    def page_applications(self):
        """Wyświetla listę zgłoszeń kandydata wraz ze statusem, informacją o ślubowaniu i ostrzeżeniem o minimum miejsc."""
        self.title('Moje zgłoszenia', 'Każdy kierunek ma własne dokumenty, opłatę i wynik. Zapisany szkic możesz uzupełnić później.')
        apps = self.data['applications']
        if not apps:
            f, l = card(32)
            l.addWidget(label('Tutaj zacznie się Twoja rekrutacja', 23, bold=True))
            l.addWidget(label('Wybierz kierunek, a następnie utwórz pierwsze zgłoszenie.', 14, MUTED))
            l.addWidget(button('Przeglądaj kierunki', lambda: self.navigate('catalog')))
            self.content.addWidget(f)
        for a in apps:
            f, l = card()
            row = box(horizontal=True)
            col = box()
            col.addWidget(label(a['name'], 20, bold=True, wrap=True))
            col.addWidget(label(f"{a['degree']} • {a['mode']} • tura {a['round']}", 12, MUTED))
            row.addLayout(col, 1)
            row.addWidget(status_chip(a['status'], a['status_label']))
            row.addWidget(button('Otwórz  →', lambda checked=False, app=a: self.application_dialog(app), secondary=True))
            l.addLayout(row)
            if a.get('sworn_at'):
                l.addWidget(label('Gratulacje! Ślubowanie zapisane — możesz obejrzeć legitymację.', 14, '#147D69', True, True))
                l.addWidget(button('Podgląd legitymacji', lambda checked=False, item=a: self.student_card(item), secondary=True))
            elif a.get('can_oath'):
                l.addWidget(label('Nabór zakończony. Otwórz zgłoszenie i złóż ślubowanie.', 14, '#147D69', True, True))
            if a['feedback']:
                l.addWidget(label(a['feedback'], 13, '#996020', wrap=True))
            offer = next(o for o in self.offers if o['id'] == a['offer_id'])
            if offer['threatened']:
                l.addWidget(label(f"Ryzyko nieuruchomienia: potwierdzono {offer['confirmed']} z minimum {offer['minimum']} miejsc. Możesz dodać zgłoszenie na inny kierunek w otwartej turze.", 13, '#996020', True, True))
                l.addWidget(button('Sprawdź alternatywne kierunki', lambda: self.navigate('catalog'), secondary=True))
            self.content.addWidget(f)
        self.content.addStretch()



    def page_thresholds(self):
        """Prezentuje tabelę opublikowanych progów punktowych z filtrami stopnia i trybu studiów."""
        self.title('Progi rekrutacyjne', 'Wyniki po zamknięciu list. „-” oznacza brak publikacji. Studia II stopnia mają próg średniej, a podyplomowe kolejność zgłoszeń.')
        filters = box(horizontal=True)
        degree = combo(DEGREES)
        mode = combo([('Wszystkie tryby', ''), ('Stacjonarne', 'S'), ('Niestacjonarne', 'N')])
        saved = self.filters.get('thresholds', {})
        degree.setCurrentIndex(max(0, degree.findData(saved.get('degree'))))
        mode.setCurrentIndex(max(0, mode.findData(saved.get('mode'))))
        filters.addWidget(degree)
        filters.addWidget(mode)
        filters.addStretch()
        self.content.addLayout(filters)
        container = QWidget()
        layout = box(container)
        self.content.addWidget(container, 1)
        def render():
            self.filters['thresholds'] = {'degree': degree.currentData(), 'mode': mode.currentData()}
            while layout.count():
                layout.takeAt(0).widget().deleteLater()
            rows = [r for r in self.threshold_rows if r['degree'] == degree.currentData() and (not mode.currentData() or mode.currentData() == r['mode'])]
            count = 3 if degree.currentData() == 'I' else 2
            values = [[r['name'], r['faculty'], 'Stacj.' if r['mode'] == 'S' else 'Niestacj.'] + [v['label'] for v in r['values']] for r in rows]
            t = table(['Kierunek', 'Wydział', 'Tryb'] + [f'Tura {n}' for n in range(1, count + 1)], values)
            t.setMinimumHeight(550)
            layout.addWidget(t)
        degree.currentIndexChanged.connect(render)
        mode.currentIndexChanged.connect(render)
        render()


    def page_notifications(self):
        """Wyświetla skrzynkę powiadomień użytkownika i bezpiecznie zamienia zaufane adresy PK na klikalne linki."""
        self.title('Powiadomienia', 'Decyzje komisji, wyniki i przypomnienia dotyczące Twoich zgłoszeń.')
        if not self.data['notifications']:
            self.content.addWidget(label('Nie masz nowych powiadomień.', 15, MUTED))
        for n in self.data['notifications']:
            f, l = card()
            l.addWidget(label(('• ' if not n['read'] else '') + n['title'], 18, NAVY, True))
            text = n['message']
            if n['title'] == WELCOME_NOTIFICATION and WELCOME_OATH_INSTRUCTION not in text:
                text += f' {WELCOME_OATH_INSTRUCTION}'
            message = label(text, 14, MUTED, wrap=True)
            if n['title'] in [WELCOME_NOTIFICATION, 'Wynik wniosku o akademik']:
                # Klikalne linki generujemy wyłącznie dla jawnej białej listy oficjalnych adresów PK.
                from admissions.campus import ACCOUNTS, ADAPCIAK, DELTA, DEPARTMENT_PLANS, HOUSING_FEES, HOUSING_URL, SCHEDULES
                trusted = {ACCOUNTS: 'Instrukcja PK', ADAPCIAK: 'Informacje o Adapciaku', DELTA: 'Delta PK',
                           HOUSING_URL: 'Osiedle Studenckie', HOUSING_FEES: 'Cennik akademików',
                           SCHEDULES: 'Informacje dla studentów', **{url: 'Plan zajęć wydziału' for url in DEPARTMENT_PLANS.values()}}
                rendered = ' '.join(f'<a href="{escape(word)}">{escape(trusted[word])}</a>' if word in trusted else escape(word)
                                    for word in text.split())
                message.setTextFormat(Qt.TextFormat.RichText)
                message.setText(rendered)
                message.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                message.setOpenExternalLinks(True)
            l.addWidget(message)
            l.addWidget(label(date(n['created_at']), 11, MUTED))
            if not n['read']:
                l.addWidget(button('Oznacz jako przeczytane',
                                   lambda ident=n['id']: self.mutate({'action': 'read_notification', 'id': ident}), secondary=True))
            self.content.addWidget(f)
        self.content.addStretch()



    def export(self, offer_id):
        """Pobiera z serwera listę przyjętych dla wybranej oferty i zapisuje ją na dysku jako plik CSV."""
        path, _ = QFileDialog.getSaveFileName(self, 'Zapisz listę przyjętych', f'przyjeci-oferta-{offer_id}.csv', 'CSV (*.csv)')
        if path:
            query = self.campaign_query()
            url = f"/export{query}{'&' if query else '?'}offer_id={offer_id}"
            self.run(lambda: self.client.request(url, binary=True), lambda data: Path(path).write_bytes(data), 'Przygotowanie eksportu…')

    def backup(self):
        """Tworzy pełną kopię zapasową bazy PostgreSQL i załączników (archiwum ZIP z sumami kontrolnymi)."""
        path, _ = QFileDialog.getSaveFileName(self, 'Zapisz kopię bazy i dokumentów', 'rekrutacja-kopia.zip', 'Archiwum ZIP (*.zip)')
        if path:
            self.run(lambda: self.client.request('/backup', {}, binary=True), lambda data: (Path(path).write_bytes(data), QMessageBox.information(self, 'Kopia zapisana', 'Kopia zawiera bazę PostgreSQL, dokumenty i sumy kontrolne. Instrukcja odtworzenia znajduje się w README.')), 'Tworzenie kopii bazy i dokumentów…')

    def publication_dialog(self, offer):
        """Otwiera historię opublikowanych wersji list rankingowych wybranej oferty z możliwością eksportu CSV."""
        def show(data):
            d = FormDialog(self, 'Opublikowane listy • ' + offer['name'], 'Każda wersja pozostaje w historii. Zmiana wyniku tworzy nową publikację.', 930)
            d.buttons.addWidget(button('Pobierz listę przyjętych (CSV)', lambda: self.export(offer['id']), secondary=True))
            if not data:
                d.form.addWidget(label('Brak opublikowanej listy.', 15, MUTED))
            for publication in data:
                d.form.addWidget(label(f"Tura {publication['round']} • wersja {publication['version']} • {date(publication['published_at'])}", 17, NAVY, True))
                rows = publication['entries']
                t = table(['Miejsce', 'Kandydat', 'Wynik', 'Decyzja'], [[e['rank'], e['candidate'], e['score'] or 'kolejność', 'Zakwalifikowano' if e['decision'] == 'qualified' else 'Rezerwa'] for e in rows], 1)
                t.setMinimumHeight(min(480, 70 + 48 * len(rows)))
                d.form.addWidget(t)
                if publication['reason']:
                    d.form.addWidget(label(publication['reason'], 13, MUTED, wrap=True))
            d.resize(930, 760)
            d.exec()
        self.run(lambda: self.client.request(f"/publications/{offer['id']}"), show, 'Pobieranie list…')


    def correction_dialog(self, app):
        """Otwiera okno korekty już opublikowanego wyniku kandydata, co generuje nową wersję listy."""
        d = FormDialog(self, 'Korekta opublikowanego wyniku', 'Zachowujemy poprzednią wersję. Zmiana przeliczy całą listę tej oferty w bieżącej turze i powiadomi kandydatów.')
        keys = ['M', 'P1', 'P2'] if app['degree'] == 'I' else ['average']
        fields = {k: field(d.form, k if k != 'average' else 'Średnia I stopnia', app['input'].get(k, '')) for k in keys}
        reason = field(d.form, 'Uzasadnienie i podstawa korekty')
        d.buttons.addWidget(button('Opublikuj nową wersję', lambda: self.mutate({'action': 'publish', 'offer_id': app['offer_id'], 'reason': reason.text(), 'correction': {'application_id': app['id'], **{k: v.text().replace(',', '.') for k, v in fields.items()}}}, d)))
        d.exec()

    def logout(self):
        """Kończy sesję na serwerze i wraca do ekranu logowania."""
        if self.client.token:
            self.run(lambda: self.client.request('/action', {'action': 'logout'}), self.reset_session)
        else:
            self.reset_session()

    def reset_session(self, result=None):
        """Czyści lokalny stan sesji, pamięć podręczną zdjęć i filtry, a następnie pokazuje ekran logowania."""
        self.client.token = ''
        self.data = {}
        self.filters = {}
        self.campaign_id = None
        self._shell_signature = None
        self.clock_chip = None
        self.photo_cache.clear()
        self.apply_account_theme('light')
        self.login_screen()

    def closeEvent(self, event):
        """Blokuje zamknięcie w trakcie aktywnej operacji oraz sprząta tunel HTTPS i sesje HTTP."""
        if self.busy:
            QMessageBox.information(self, 'Trwa operacja', 'Poczekaj na zakończenie bieżącej operacji przed zamknięciem programu.')
            event.ignore()
            return
        if self.tunnel is not None:
            try:
                self.tunnel.stop()
            except Exception:
                pass
            self.tunnel = None
            self.public_url = ''
        try:
            self.client.close()
        except Exception:
            pass
        event.accept()
