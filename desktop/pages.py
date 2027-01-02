"""Główne podstrony robocze aplikacji desktopowej: synchronizacja z serwerem, pulpity, weryfikacja i administracja.

Plik zawiera miksin WorkspacePages wpinany do głównego okna (app.py). Odpowiada za pobieranie
i cykliczne sprawdzanie stanu naboru z serwera API, wyświetlanie pulpitu ze statystykami,
tabeli weryfikacji zgłoszeń, rankingu na żywo, harmonogramu tur oraz pełnego panelu „Administracja”
(tunel HTTPS, symulacja etapów, zarządzanie kontami, centrum CMS i kopie zapasowe z audytem).
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from PySide6.QtWidgets import QLineEdit, QMessageBox, QFileDialog, QApplication, QGridLayout, QProgressBar, QTabWidget
from .widgets import *
from .visuals import RoundTimeline, tint
from .client import asynchronously
from .theme import DARK_PANEL
from shiboken6 import isValid

DEGREES = [('I stopień', 'I'), ('II stopień', 'II'), ('Podyplomowe', 'PG')]


def date(value):
    """Formatuje znacznik czasu ISO-8601 z serwera na czytelny lokalny zapis (DD.MM.RRRR, GG:MM)."""
    if not value:
        return '—'
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone().strftime('%d.%m.%Y, %H:%M')


def dialog(*args, **kwargs):
    """Tworzy standardowe okno dialogowe FormDialog bez cyklicznego importowania desktop/app.py na starcie."""
    from .app import FormDialog
    return FormDialog(*args, **kwargs)


class WorkspacePages:
    """Miksin głównych widoków roboczych: odświeżanie danych, odpytywanie serwera, pulpity, weryfikacja, ranking i administracja."""

    def campaign_query(self):
        """Buduje opcjonalny parametr zapytania HTTP dla wybranej archiwalnej edycji naboru."""
        return f'?campaign_id={self.campaign_id}' if self.campaign_id else ''

    def refresh(self, after=None):
        """Równolegle pobiera stan przestrzeni roboczej, katalog, progi oraz treści CMS i odświeża aktywną stronę."""
        if self.current == 'login' or self.busy:
            return
        query, token = self.campaign_query(), self.client.token
        scroll = self.page.verticalScrollBar().value() if hasattr(self, 'page') and isValid(self.page) else 0
        def fetch():
            data = self.client.request('/workspace' + query) if token else self.data
            selected_query = f"?campaign_id={data['campaign']['id']}" if token else query
            def safe_editorial():
                try:
                    return self.client.request('/editorial')
                except Exception:
                    return {}
            with ThreadPoolExecutor(max_workers=3) as pool:
                # Katalog, progi i treści CMS pobieramy równolegle, aby skrócić czas odświeżania po sieci.
                f_cat = pool.submit(self.client.request, '/catalog' + selected_query)
                f_thr = pool.submit(self.client.request, '/thresholds' + selected_query)
                f_ed = pool.submit(safe_editorial)
                return data, f_cat.result(), f_thr.result(), f_ed.result()
        def done(result):
            if token != self.client.token:
                return
            self.data, self.offers, self.threshold_rows, self.editorial = result
            self.apply_account_theme(self.data['user'].get('theme'))
            self.sync_revision = self.data.get('revision')
            same_shell = (
                self._shell_signature == self._compute_shell_signature()
                and hasattr(self, 'pages') and isValid(self.pages)
            )
            if same_shell:
                if 'campaign' in self.data and self.clock_chip is not None and isValid(self.clock_chip):
                    self.clock_chip.setText('Czas naboru: ' + date(self.data['campaign']['now']))
                if hasattr(self, 'sync_notice') and isValid(self.sync_notice):
                    self.sync_notice.hide()
                self.navigate(self.current, animate_override=False)
            else:
                self.shell()
            self.page.verticalScrollBar().setValue(scroll)
            if callable(after):
                after()
        self.run(fetch, done, 'Odświeżanie danych z serwera…')

    def poll_server(self):
        """Cyklicznie sprawdza rewizję stanu naboru na serwerze; odświeża widok albo pokazuje baner przy otwartym oknie modalnym."""
        if not self.client.token or self.sync_busy or self.busy or self.current == 'login':
            return
        self.sync_busy = True
        token = self.client.token
        query = self.campaign_query()
        def done(state):
            self.sync_busy = False
            if token != self.client.token or query != self.campaign_query() or 'campaign' not in self.data:
                return
            campaign = self.data['campaign']
            phase_changed = (state['campaign_id'] != campaign['id'] or state['phases'] != campaign['phases']
                             or state['closed'] != campaign['closed'])
            if state['revision'] != self.sync_revision or phase_changed:
                modal = QApplication.activeModalWidget()
                editing_accounts = self.current == 'admin' and self.filters.get('admin_tab') == 'Konta i pomoc'
                # Jeśli użytkownik edytuje formularz lub okno modalne, nie przerywamy mu pracy — pokazujemy tylko baner.
                if modal or self.current == 'profile' or editing_accounts:
                    self.sync_notice.setText('Stan naboru się zmienił. Zakończ edycję i odśwież widok.')
                    self.sync_notice.show()
                    if phase_changed and hasattr(modal, 'sync_banner'):
                        modal.sync_banner.show()
                else:
                    self.refresh()
        def fail(message):
            self.sync_busy = False
            if token != self.client.token:
                if not self.client.token and self.data:
                    self.reset_session()
                return
            self.statusBar().showMessage(message)
        self.tasks.append(asynchronously(lambda: self.client.request('/state' + query), done, fail))
        self.tasks = self.tasks[-20:]

    def page_dashboard(self):
        """Wybiera pulpit odpowiedni do roli: statystyki naboru dla pracownika lub kartę kroków kandydata."""
        if self.role in ['commission', 'admin']:
            self.staff_dashboard()
            return
        from .dashboard import CampusSlideshow, campus_resources
        from .onboarding import onboarding

        self.title(f"Dzień dobry, {self.data['user']['first_name']}", 'Twój nabór na Politechnikę Krakowską')
        apps = self.data['applications']
        household = self.data['housing']
        profile = self.data['profile']
        panels = QGridLayout()
        panels.setSpacing(16)
        panels.setColumnStretch(0, 7)
        panels.setColumnStretch(1, 5)
        f, l = card()
        l.addWidget(label('Twój następny krok', 22, bold=True))
        pending = next((a for a in apps if a.get('can_oath')), None)
        pending = pending or next((a for a in apps if a['status'] in ['qualified', 'correction', 'draft']), None)
        pending = pending or next((a for a in apps if a['status'] in ['confirmed', 'submitted', 'verified']), None)
        if not (profile['complete'] and profile['photo']) and not (pending and pending['status'] == 'confirmed'):
            l.addWidget(label('Uzupełnij dane i zdjęcie, aby złożyć zgłoszenie.', 15, NAVY, True, True))
            l.addStretch()
            l.addWidget(button('Uzupełnij profil', lambda: self.navigate('profile')))
        else:
            l.addWidget(label(pending['name'] if pending else 'Wybierz kierunek studiów', 17, NAVY, True, True))
            if pending and pending.get('sworn_at'):
                step = 'Gratulacje! Zaczynasz nowy rozdział.'
            elif pending and pending.get('can_oath'):
                step = 'Możesz teraz złożyć ślubowanie.'
            else:
                step = pending['status_help'] if pending else 'Przejrzyj ofertę wydziałów i sprawdź wymagania.'
            l.addWidget(label(step, 14, MUTED, wrap=True))
            l.addStretch()
            l.addWidget(button('Otwórz zgłoszenie' if pending else 'Poznaj kierunki', lambda: self.application_dialog(pending) if pending else self.navigate('catalog')))
        panels.addWidget(f, 0, 0)
        confirmed = {a['offer_id'] for a in apps if a['degree'] in ['I', 'II'] and a['status'] == 'confirmed'}
        starting = next((o for o in self.offers if o['id'] in confirmed and o.get('launch_ready')), None)

        agenda, contents = card(18)
        contents.addWidget(label('Terminy i sprawy studenckie', 18, NAVY, True, True))
        if household['published']:
            contents.addWidget(label('Wyniki naboru są już dostępne.', 13, MUTED, wrap=True))
        else:
            ends = sorted(r['application_end'] for r in self.data['campaign']['rounds'] if r['application_end'] > self.data['campaign']['now'])
            if ends:
                contents.addWidget(label('Najbliższe zamknięcie zapisów', 12, MUTED, wrap=True))
                contents.addWidget(label(date(ends[0]), 15, NAVY, True))
        contents.addStretch()
        shortcuts = box(horizontal=True, spacing=8)
        shortcuts.addWidget(button('Harmonogram', lambda: self.navigate('timeline'), secondary=True), 1)
        request = household['request']
        housing_label = f"Akademiki · {request['label']}" if request else 'Akademiki'
        shortcuts.addWidget(button(housing_label, lambda: self.navigate('housing'), secondary=True), 1)
        contents.addLayout(shortcuts)
        panels.addWidget(agenda, 0, 1)
        gallery_row = 1
        if starting:
            panels.addWidget(onboarding(starting), 1, 0, 1, 2)
            gallery_row = 2
        panels.addWidget(CampusSlideshow(lambda: self.navigate('krakow')), gallery_row, 0)
        panels.addWidget(campus_resources(), gallery_row, 1)
        self.content.addLayout(panels)
        self.content.addStretch()

    def staff_dashboard(self):
        """Wyświetla pulpit administratora i komisji: kluczowe wskaźniki, rekomendowany krok oraz wykresy zgłoszeń."""
        self.title('Pulpit rekrutacji', self.data['campaign']['name'].removesuffix(' • demonstracja'))
        data = self.data['insights']
        metrics = box(horizontal=True, spacing=14)
        for title, key, color in [('Kandydaci', 'candidates', NAVY), ('Złożone zgłoszenia', 'applications', '#00679C'),
                                  ('Do sprawdzenia lub uzupełnienia', 'pending', '#996020'),
                                  ('Oczekują na potwierdzenie', 'qualified', '#714696'),
                                  ('Potwierdzone miejsca', 'confirmed', '#147D69')]:
            panel, body = card(16)
            body.addWidget(label(f"{data[key]:,}".replace(',', '\u202f'), 34, color, True))
            body.addWidget(label(title, 13, MUTED, True, True))
            body.addStretch()
            metrics.addWidget(panel, 1)
        self.content.addLayout(metrics)
        next_panel, body = card(18)
        body.addWidget(label('Następne działanie', 20, NAVY, True))
        ready = sum(o['publication_phase'] == 'ready' for o in self.offers)
        if self.data['campaign']['closed']:
            message = f"Uruchomione warianty kierunków: {sum(o['state'] == 'launched' for o in self.offers)} / {len(self.offers)}."
        elif self.data['can_create_offer']:
            message = 'Nabór jeszcze się nie rozpoczął. Możesz przygotować katalog ofert.'
        elif ready:
            message = f"Listy gotowe do publikacji: {ready}. Po ogłoszeniu wyników zakwalifikowani mogą potwierdzić miejsce."
        elif data['pending']:
            message = f"Do weryfikacji lub uzupełnienia pozostało {data['pending']} zgłoszeń."
        elif data['qualified']:
            message = f"Na potwierdzenie kandydata czeka {data['qualified']} miejsc."
        else:
            message = 'Terminy zamknięcia zapisów i ogłoszenia wyników znajdziesz w harmonogramie.'
        body.addWidget(label(message, 14, MUTED, wrap=True))
        actions = box(horizontal=True, spacing=8)
        primary_key = 'catalog' if ready else ('review' if data['pending'] else 'timeline')
        for title, key in [('Weryfikacja zgłoszeń', 'review'), ('Kierunki i listy', 'catalog'), ('Harmonogram', 'timeline')]:
            actions.addWidget(button(title, lambda checked=False, key=key: self.navigate(key), secondary=(key != primary_key)))
        actions.addStretch()
        body.addLayout(actions)
        self.content.addWidget(next_panel)

        charts = box(horizontal=True, spacing=16)
        popular, ranking = card(18)
        ranking.addWidget(label('Najczęściej wybierane kierunki', 19, NAVY, True, True))
        ranking.addWidget(label('Liczba złożonych zgłoszeń we wszystkich trybach', 12, MUTED, wrap=True))
        totals, colors = Counter(), {}
        for offer in self.offers:
            total = data['by_offer'].get(str(offer['id']), 0)
            totals[offer['name']] += total
            colors[offer['name']] = offer['color']
        top = [(name, count) for name, count in totals.most_common(6) if count]
        for name, value in top:
            row = box(horizontal=True, spacing=8)
            row.addWidget(label(name, 13, NAVY, wrap=True), 1)
            row.addWidget(label(value, 14, NAVY, True))
            ranking.addLayout(row)
            bar = QProgressBar()
            bar.setRange(0, top[0][1])
            bar.setValue(value)
            bar.setTextVisible(False)
            bar.setFixedHeight(7)
            bar.setAccessibleName(f'{name}, {value} zgłoszeń')
            style = f'QProgressBar::chunk {{ border-radius:3px; background:{colors[name]}; }}'
            set_themed_style(bar, 'QProgressBar { border:none; border-radius:3px; background:#EAF0F7; }' + style,
                             f'QProgressBar {{ border:none; border-radius:3px; background:{DARK_PANEL}; }}' + style)
            ranking.addWidget(bar)
        if not top:
            ranking.addWidget(label('Pojawią się po złożeniu pierwszych zgłoszeń.', 13, MUTED, wrap=True))
        ranking.addStretch()
        charts.addWidget(popular, 1)
        rounds_card, breakdown = card(18)
        breakdown.addWidget(label('Zgłoszenia według tur', 19, NAVY, True))
        counts = {(v['degree'], v['round']): v['applications'] for v in data['by_round']}
        rows = [[name, *(counts.get((code, n), 0) if (code == 'I' or n < 3) else '—' for n in (1, 2, 3))]
                for name, code in DEGREES]
        t = table(['Stopień', 'Tura 1', 'Tura 2', 'Tura 3'], rows)
        for r_idx in range(t.rowCount()):
            for c_idx in (1, 2, 3):
                t.item(r_idx, c_idx).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        t.setFixedHeight(200)
        breakdown.addWidget(t)
        breakdown.addWidget(label('Zgłoszenie liczy się w ostatniej turze, w której uczestniczyło.', 12, MUTED, wrap=True))
        breakdown.addStretch()
        charts.addWidget(rounds_card, 1)
        self.content.addLayout(charts)
        self.content.addStretch()

    def page_review(self):
        """Buduje tabelę weryfikacji zgłoszeń z filtrami, wielokrotnym zaznaczaniem i akcją zbiorczego zatwierdzania."""
        self.title('Weryfikacja zgłoszeń', 'Sprawdź dokumenty, opłatę i zdjęcie z profilu. Gotowe zgłoszenia trafią do rankingu.')
        saved = self.filters.get('review', {})
        choices = [('Wszystkie statusy',''),('Szkic','draft'),('Do weryfikacji','submitted'),('Do uzupełnienia','correction'),
            ('Dokumenty zatwierdzone','verified'),('Oczekuje na potwierdzenie miejsca','qualified'),('Miejsce potwierdzone','confirmed'),
            ('Lista rezerwowa','waitlist'),('Brak potwierdzenia — termin minął','expired'),('Odrzucone','rejected'),('Wycofane','withdrawn'),('Kierunek nieuruchomiony','canceled')]
        search = QLineEdit(saved.get('search',''))
        search.setPlaceholderText('Kandydat lub kierunek…')
        status, mode = combo(choices,'Status zgłoszenia'),combo([('Wszystkie tryby',''),('Stacjonarne','S'),('Niestacjonarne','N')],'Tryb studiów')
        for key,item in [('status',status),('mode',mode)]:
            item.setCurrentIndex(max(0,item.findData(saved.get(key))))
        filters = box(horizontal=True)
        filters.addWidget(search,2)
        filters.addWidget(status,2)
        filters.addWidget(mode,1)
        self.content.addLayout(filters)
        holder=QWidget(); layout=box(holder)
        self.content.addWidget(holder,1)
        selected=set()
        def render():
            self.filters['review']={'search':search.text(),'status':status.currentData(),'mode':mode.currentData()}
            while layout.count():
                item=layout.takeAt(0)
                if item.widget(): item.widget().deleteLater()
            apps=[a for a in self.data['applications'] if (not status.currentData() or a['status']==status.currentData()) and (not mode.currentData() or a['mode_code']==mode.currentData()) and search.text().casefold() in (a['candidate']+' '+a['name']).casefold()]
            t=table(['✓','Kandydat','Kierunek','Tryb','Stopień','Tura','Status'],[['',a['candidate'],a['name'],a['mode'],a['degree'],a['round'],a['status_label']] for a in apps],2)
            t.setUpdatesEnabled(False)
            t.blockSignals(True)
            t.setMinimumHeight(420)
            for i,a in enumerate(apps):
                t.item(i, 2).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.item(i, 4).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.item(i, 5).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item=t.item(i,0)
                flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                if a['status'] == 'submitted':
                    item.setFlags(flags | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if a['id'] in selected else Qt.CheckState.Unchecked)
                else:
                    item.setFlags(flags)
            t.blockSignals(False)
            t.setUpdatesEnabled(True)
            def checked(item):
                if item.column()==0:
                    ident=apps[item.row()]['id']
                    selected.add(ident) if item.checkState()==Qt.CheckState.Checked else selected.discard(ident)
            t.itemChanged.connect(checked)
            t.cellDoubleClicked.connect(lambda r,c:self.application_dialog(apps[r]) if c else None)
            layout.addWidget(t)
            actions=QWidget(); row=box(actions,horizontal=True)
            def all_pending():
                t.setUpdatesEnabled(False)
                for i,a in enumerate(apps):
                    if a['status'] == 'submitted':
                        t.item(i,0).setCheckState(Qt.CheckState.Checked)
                t.setUpdatesEnabled(True)
            row.addWidget(button('Zaznacz oczekujące',all_pending,secondary=True))
            row.addWidget(button('Zatwierdź zaznaczone…',lambda:self.batch_dialog(
                'verify',[a['id'] for a in apps if a['id'] in selected and a['status'] == 'submitted']),secondary=True))
            row.addWidget(button('Otwórz zgłoszenie',lambda:self.application_dialog(apps[t.currentRow()]) if t.currentRow()>=0 else None))
            layout.addWidget(actions)
        search_timer = QTimer(holder)
        search_timer.setSingleShot(True)
        search_timer.setInterval(120)
        search_timer.timeout.connect(render)
        def on_search_changed():
            self.filters.setdefault('review', {})['search'] = search.text()
            search_timer.start()
        for item in [status,mode]: item.currentIndexChanged.connect(render)
        search.textChanged.connect(on_search_changed)
        render()

    def page_ranking(self):
        """Wyświetla katalog ofert posortowany liczbą zgłoszeń z szybkim otwarciem rankingu na żywo lub list."""
        self.title('Ranking na żywo', 'Wybierz ofertę, aby zobaczyć bieżącą punktację, granicę przyjęcia i stan weryfikacji.')
        saved = self.filters.get('ranking', {})
        search = QLineEdit(saved.get('search', ''))
        search.setPlaceholderText('Szukaj kierunku…')
        search.setAccessibleName('Szukaj kierunku w rankingu')
        faculty = combo([('Wszystkie wydziały', '')] + [(f['code'], f['code']) for f in self.data['faculties']], 'Wydział')
        degree = combo([('Wszystkie stopnie', '')] + DEGREES, 'Stopień studiów')
        mode = combo([('Wszystkie tryby', ''), ('Stacjonarne', 'S'), ('Niestacjonarne', 'N')], 'Tryb studiów')
        controls = {'faculty': faculty, 'degree': degree, 'mode': mode}
        filters = box(horizontal=True)
        filters.addWidget(search, 2)
        for name, control in controls.items():
            control.setCurrentIndex(max(0, control.findData(saved.get(name))))
            filters.addWidget(control, 1)
        self.content.addLayout(filters)

        metrics = box(horizontal=True)
        for title, key in [('Złożone zgłoszenia', 'applications'), ('Do weryfikacji', 'pending'), ('Potwierdzone miejsca', 'confirmed')]:
            panel, metric = card(13)
            metric.addWidget(label(self.data['insights'][key], 25, NAVY, True))
            metric.addWidget(label(title, 12, MUTED, wrap=True))
            metrics.addWidget(panel, 1)
        self.content.addLayout(metrics)
        result_count = label('', 13, MUTED)
        self.content.addWidget(result_count)
        grid = table(['Kierunek', 'Wydział', 'Stopień', 'Tryb', 'Tura', 'Zgłoszenia'], [])
        grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        grid.setMinimumHeight(340)
        self.content.addWidget(grid, 1)
        visible = []
        actions = box(horizontal=True)
        live = button('Otwórz bieżący ranking', lambda: open_selected(True))
        published = button('Otwórz opublikowane listy', lambda: open_selected(False), secondary=True)
        actions.addStretch()
        actions.addWidget(published)
        actions.addWidget(live)
        self.content.addLayout(actions)

        def selected_offer():
            row = grid.currentRow()
            return visible[row] if 0 <= row < len(visible) else None

        def selection_changed():
            offer = selected_offer()
            live.setEnabled(bool(offer and offer['round'] and not offer['campaign_closed']))
            published.setEnabled(bool(offer))
            self.filters['ranking']['selected'] = offer['id'] if offer else None

        def open_selected(is_live):
            offer = selected_offer()
            if offer:
                if is_live and live.isEnabled():
                    self.ranking_dialog(offer)
                else:
                    self.publication_dialog(offer)

        def render():
            previous = self.filters.get('ranking', {}).get('selected')
            state = {key: control.currentData() for key, control in controls.items()}
            self.filters['ranking'] = {**state, 'search': search.text()}
            totals = self.data['insights']['by_offer']
            visible[:] = sorted((o for o in self.offers
                                 if all(not value or o[key] == value for key, value in state.items())
                                 and search.text().strip().casefold() in o['name'].casefold()),
                                key=lambda o: (-totals.get(str(o['id']), 0), o['name'], o['degree'], o['mode']))
            grid.blockSignals(True)
            grid.clearContents()
            grid.setRowCount(len(visible))
            for i, item in enumerate(visible):
                values = [item['name'], item['faculty'], item['degree'], item['mode_label'], item['round'] or '—', totals.get(str(item['id']), 0)]
                for column, val in enumerate(values):
                    cell = QTableWidgetItem(str(val))
                    cell.setToolTip(str(val))
                    grid.setItem(i, column, cell)
            if visible:
                row = next((i for i, offer in enumerate(visible) if offer['id'] == previous), 0)
                grid.setCurrentCell(row, 0)
            grid.blockSignals(False)
            selection_changed()
            result_count.setText(f'Pasujące oferty: {len(visible)}' if visible else 'Brak ofert pasujących do filtrów.')

        grid.itemSelectionChanged.connect(selection_changed)
        grid.cellDoubleClicked.connect(lambda *_: open_selected(live.isEnabled()))
        search.textChanged.connect(render)
        for control in controls.values():
            control.currentIndexChanged.connect(render)
        render()

    def page_timeline(self):
        """Prezentuje osie czasu wszystkich tur dla I stopnia, II stopnia i studiów podyplomowych z opcją edycji dat."""
        trailing = None
        if self.role == 'admin':
            from .cms_dialogs import open_schedule_edit_dialog
            trailing = button('Edytuj nazwę / harmonogram', lambda: open_schedule_edit_dialog(self), secondary=True)
        self.title('Rekrutacja krok po kroku','Zapisy → ogłoszenie wyników po weryfikacji → potwierdzenie miejsca. Wszystkie komputery korzystają z czasu serwera.', trailing=trailing)
        c=self.data['campaign']
        for (title,degree),color in zip(DEGREES,['#0077B6','#4E7C20','#714696']):
            f,l=card()
            l.addWidget(label(title,22,color,True))
            for r in c['rounds']:
                if r['degree']==degree: l.addWidget(RoundTimeline(r,c['now'],color))
            self.content.addWidget(f)
        self.content.addWidget(label('Minimalną liczbę miejsc znajdziesz przy danej ofercie. Po zamknięciu naboru system potwierdzi uruchomione kierunki i rozpatrzy wnioski o akademik.',13,MUTED,wrap=True))

    def page_admin(self):
        """Buduje panel administracyjny z zakładkami: Portal i sieć, Nabór i symulacja, Konta i pomoc, Treści i katalog oraz Kopie i audyt."""
        self.title('Administracja', 'Udostępnianie portalu, konta użytkowników, harmonogram i kopie zapasowe.')
        c = self.data['campaign']
        now = datetime.fromisoformat(c['now'].replace('Z', '+00:00'))
        tabs = QTabWidget()

        def make_tab():
            w = QWidget()
            lay = box(w, spacing=14)
            lay.setAlignment(Qt.AlignmentFlag.AlignTop)
            return w, lay

        # --- Zakładka: Portal webowy i sieć (widoczna, gdy dostępna jest informacja o połączeniu) ---
        if self.connection_info:
            net_tab, net_lay = make_tab()
            f, l = card()
            l.addWidget(label('Portal webowy i połączenie zespołu', 20, bold=True))
            mode = self.connection_info['mode']
            if mode == 'host':
                from networking import CloudflareTunnel, lan_ipv4_addresses, team_pairing_code, validate_public_url
                from .qr import QrWidget
                port = self.connection_info['port']
                code = team_pairing_code()
                lan_hosts = lan_ipv4_addresses(self.connection_info.get('addresses'))
                lan_urls = [f'https://{h}:{port}' for h in lan_hosts]

                l.addWidget(label('Dostęp przez Internet (Cloudflare Tunnel — bez hostingu, zaufany HTTPS)', 14, NAVY, True))
                l.addWidget(label(
                    'Kandydaci i komisja otwierają link w przeglądarce bez pobierania aplikacji. '
                    'Inni administratorzy wklejają ten sam link w aplikacji desktopowej.',
                    12, MUTED, wrap=True))

                tunnel_active = bool(self.public_url and self.tunnel and self.tunnel.running)
                if self.public_url and not tunnel_active:
                    self.public_url = ''
                    self.tunnel = None
                tunnel_box = box(horizontal=True, spacing=16)
                tunnel_left = box(spacing=8)
                tunnel_status = label(
                    f'Tunel aktywny · {self.public_url}' if tunnel_active else 'Tunel wyłączony. Kliknij, aby udostępnić portal przez zaufany HTTPS.',
                    13, '#0F6A58' if tunnel_active else MUTED, tunnel_active, True)
                tunnel_left.addWidget(tunnel_status)
                tunnel_actions = box(horizontal=True, spacing=8)
                toggle_btn = button('Wyłącz tunel' if tunnel_active else 'Włącz tunel HTTPS',
                                    lambda: None, secondary=tunnel_active)
                copy_tunnel_btn = copy_button('Kopiuj link', lambda: self.public_url)
                copy_tunnel_btn.setEnabled(tunnel_active)
                open_portal_btn = button('Otwórz portal', self.open_web_portal, secondary=True)
                open_portal_btn.setIcon(line_icon('external', NAVY))
                tunnel_actions.addWidget(toggle_btn)
                tunnel_actions.addWidget(copy_tunnel_btn)
                tunnel_actions.addWidget(open_portal_btn)
                tunnel_actions.addStretch()
                tunnel_left.addLayout(tunnel_actions)

                fixed_row = box(horizontal=True, spacing=8)
                fixed_input = QLineEdit(self.fixed_public_url)
                fixed_input.setPlaceholderText('Stały link HTTPS (np. Tailscale Funnel: https://nazwa.ts.net)')
                fixed_input.setAccessibleName('Stały adres publiczny HTTPS')
                fixed_row.addWidget(fixed_input, 1)
                qr_widget = QrWidget(self.public_url or self.fixed_public_url or (lan_urls[0] if lan_urls else f'https://127.0.0.1:{port}'))

                def save_fixed():
                    raw = fixed_input.text().strip()
                    if not raw:
                        self.fixed_public_url = ''
                        qr_widget.set_text(self.public_url or (lan_urls[0] if lan_urls else f'https://127.0.0.1:{port}'))
                        return
                    try:
                        self.fixed_public_url = validate_public_url(raw)
                        fixed_input.setText(self.fixed_public_url)
                        qr_widget.set_text(self.public_url or self.fixed_public_url)
                    except ValueError as error:
                        QMessageBox.warning(self, 'Adres publiczny', str(error))

                fixed_row.addWidget(button('Zastosuj link', save_fixed, secondary=True))
                tunnel_left.addLayout(fixed_row)
                tunnel_box.addLayout(tunnel_left, 1)
                tunnel_box.addWidget(qr_widget)
                l.addLayout(tunnel_box)

                def toggle_tunnel():
                    if self.tunnel and self.tunnel.running:
                        self.tunnel.stop()
                        self.tunnel = None
                        self.public_url = ''
                        self.navigate('admin')
                        return
                    toggle_btn.setEnabled(False)
                    tunnel_status.setText('Uruchamianie tunelu Cloudflare i weryfikacja DNS (ok. 10–30 s)…')
                    tunnel = CloudflareTunnel(f'https://127.0.0.1:{port}')
                    self.tunnel = tunnel

                    def started(url):
                        self.tunnel = tunnel
                        self.public_url = url
                        if self.current == 'admin':
                            self.navigate('admin')

                    def failed(err):
                        tunnel.stop()
                        if self.tunnel is tunnel:
                            self.tunnel = None
                        if isValid(tunnel_status):
                            tunnel_status.setText(err)
                            toggle_btn.setEnabled(True)

                    self.tasks.append(asynchronously(tunnel.start, started, failed))
                    self.tasks = self.tasks[-20:]

                toggle_btn.clicked.connect(toggle_tunnel)

                l.addWidget(label('Sieć lokalna (Wi-Fi / LAN — offline, HTTPS z parowaniem kodem)', 14, NAVY, True))
                pairing = box(horizontal=True)
                pairing.addWidget(label(f'Kod połączenia · {code}', 15, bold=True), 1)
                pairing.addWidget(copy_button('Kopiuj kod', code))
                l.addLayout(pairing)
                if lan_urls:
                    lan_row = box(horizontal=True, spacing=8)
                    address = combo([(u, u) for u in lan_urls], 'Adres LAN serwera')
                    lan_row.addWidget(address, 1)
                    lan_row.addWidget(copy_button('Kopiuj LAN', lambda: address.currentData()))
                    lan_row.addWidget(button('QR dla LAN', lambda: qr_widget.set_text(address.currentData()), secondary=True))
                    l.addLayout(lan_row)
                l.addWidget(label(
                    'Na drugim komputerze administratora wybierz „Połącz z serwerem w sieci”. Po pierwszym parowaniu certyfikat jest zapamiętywany automatycznie.',
                    12, MUTED, wrap=True))
                if c['demo'] and self.demo_password:
                    demo_row = box(horizontal=True, spacing=8)
                    demo_row.addWidget(label(f'Hasło kont demo tej instalacji · {self.demo_password}', 12, NAVY, True), 1)
                    demo_row.addWidget(copy_button('Kopiuj hasło demo', self.demo_password))
                    l.addLayout(demo_row)
            else:
                url = self.portal_url()
                l.addWidget(label(
                    f'Połączono z serwerem: {url}' if mode == 'client'
                    else f'Tryb lokalny (portal webowy: {url}). Aby udostępnić portal w sieci lub przez Internet, przy uruchomieniu wybierz „Uruchom serwer dla zespołu”.',
                    13, MUTED, wrap=True))
                btn_row = box(horizontal=True, spacing=8)
                open_local_btn = button('Otwórz portal w przeglądarce', self.open_web_portal, secondary=True)
                open_local_btn.setIcon(line_icon('external', NAVY))
                btn_row.addWidget(open_local_btn)
                btn_row.addStretch()
                l.addLayout(btn_row)
            net_lay.addWidget(f)
            tabs.addTab(net_tab, 'Portal i sieć')

        # --- Zakładka: Nabór i symulacja ---
        stage_tab, stage_lay = make_tab()
        f, l = card()
        l.addWidget(label('Następny etap rekrutacji', 20, bold=True))

        def play(scenario):
            messages = {
                'planning': 'Ustawić zegar pustej edycji dzień przed rozpoczęciem zapisów i przejść do konfiguracji kierunków?',
                'step': 'Rozpatrzyć dokumenty demo, opublikować gotowe wyniki i potwierdzić miejsca kont demo w najbliższym etapie?',
                'final': 'Przeprowadzić pozostałe etapy dla kandydatów demo aż do decyzji o uruchomieniu kierunków?',
                'populate': 'Dodać do pustej edycji kandydatów, zdjęcia i dokumenty demonstracyjne?',
                'ready': 'Rozpatrzyć oczekujące zgłoszenia kandydatów demo według scenariusza?',
            }
            if QMessageBox.question(self, 'Symulacja naboru', messages[scenario]) == QMessageBox.StandardButton.Yes:
                def done(result):
                    if scenario == 'planning':
                        self.current = 'catalog'
                    QMessageBox.information(self, 'Scenariusz', result['message'])
                self.mutate({'action': 'demo_scenario', 'campaign_id': c['id'], 'scenario': scenario}, done=done)

        milestones = {}
        for r in c['rounds']:
            for key in ['start', 'application_end', 'end']:
                moment = r[key]
                if datetime.fromisoformat(moment.replace('Z', '+00:00')) > now:
                    milestones.setdefault(moment, []).append((r['degree'], r['number'], key))
        names = {'I': 'I stopień', 'II': 'II stopień', 'PG': 'Podyplomowe'}
        values = []
        for moment, events in sorted(milestones.items()):
            grouped = {}
            for degree, number, event in sorted(events):
                grouped.setdefault((number, event), []).append(names[degree])
            labels_map = {'start': 'otwarcie zapisów', 'application_end': 'koniec zapisów', 'end': 'koniec potwierdzeń'}
            descriptions = [f"{' i '.join(degrees)} · tura {number} · {labels_map[event]}"
                            for (number, event), degrees in sorted(grouped.items())]
            values.append((f"{date(moment)} · " + ('Koniec naboru' if moment == c['end'] else '  |  '.join(descriptions)), moment))

        if c['demo'] and values and not c['closed']:
            l.addWidget(label(values[0][0], 15, NAVY, True, True))
            l.addWidget(label('W trybie automatycznym serwer ocenia dokumenty demo, publikuje gotowe listy i potwierdza miejsca kont demo. Zgłoszenia spoza kont demo komisja ocenia ręcznie, a kandydaci sami potwierdzają miejsce.', 13, MUTED, wrap=True))
            l.addWidget(button('Wykonaj następny etap', lambda: play('step')))
            l.addWidget(label('Ustawienie zegara naboru', 13, MUTED, True))
            target = combo(values, 'Etap naboru')
            row = box(horizontal=True)
            row.addWidget(target, 1)
            def advance():
                if QMessageBox.question(self, 'Zmiana etapu', 'Przesunąć wspólny zegar rekrutacji? Potwierdzenia, których termin minie, wygasną.') == QMessageBox.StandardButton.Yes:
                    self.mutate({'action': 'clock', 'campaign_id': c['id'], 'target': target.currentData()})
            row.addWidget(button('Ustaw zegar', advance, secondary=True))
            l.addLayout(row)
            l.addWidget(label('Tryb ręczny wymaga publikacji gotowych list w zakładce „Kierunki i listy”.', 12, MUTED, wrap=True))
        elif not c['closed']:
            l.addWidget(label(values[0][0] if values else 'Wszystkie terminy upłynęły.', 15, NAVY, True, True))
        if c['closed']:
            l.addWidget(label('Nabór zakończony. Wyniki tej edycji są dostępne w archiwum.', 14, MUTED, wrap=True))
            def restart():
                if QMessageBox.question(self, 'Nowa edycja', 'Rozpocząć nową edycję z tymi samymi kierunkami? Obecne wyniki i zgłoszenia pozostaną w archiwum.') == QMessageBox.StandardButton.Yes:
                    self.mutate({'action': 'restart', 'campaign_id': c['id']}, done=lambda r: setattr(self, 'campaign_id', None))
            l.addWidget(button('Rozpocznij nową edycję rekrutacji', restart))
        stage_lay.addWidget(f)

        if c['demo'] and not c['closed']:
            sf, sl = card()
            sl.addWidget(label('Symulacja naboru', 19, bold=True))
            sim_row = box(horizontal=True, spacing=8)
            if not c['scenario'] and not self.data['applications']:
                sim_row.addWidget(button('Zaplanuj ofertę przed 1. turą', lambda: play('planning'), secondary=True))
                sim_row.addWidget(button('Dodaj kandydatów demo', lambda: play('populate'), secondary=True))
            sim_row.addWidget(button('Rozpatrz zgłoszenia przykładowe', lambda: play('ready'), secondary=True))
            sim_row.addWidget(button('Odtwórz nabór do ślubowania', lambda: play('final'), secondary=True))
            sim_row.addStretch()
            sl.addLayout(sim_row)
            stage_lay.addWidget(sf)
        tabs.addTab(stage_tab, 'Nabór i symulacja')

        # --- Zakładka: Konta i pomoc ---
        acc_tab, acc_lay = make_tab()
        f, l = card()
        l.addWidget(label('Konta użytkowników i pomoc awaryjna', 20, bold=True))
        l.addWidget(label(
            'Wyszukaj konto, aby pomóc w razie utraty hasła lub Authenticatora. Zmiana roli dotyczy wyłącznie kont pracowników uczelni (Komisja ↔ Administrator); konta kandydata nie można zmienić w pracownika.',
            12, MUTED, wrap=True))
        search_row = box(horizontal=True, spacing=8)
        search_state = self.filters.setdefault('admin_accounts', {})
        user_search = QLineEdit(search_state.get('query', ''))
        user_search.setPlaceholderText('Szukaj konta (e-mail, imię, nazwisko)…')
        user_search.setAccessibleName('Szukaj konta użytkownika')
        search_row.addWidget(user_search, 1)
        search_btn = button('Szukaj', lambda: None, secondary=True)
        search_row.addWidget(search_btn)
        l.addLayout(search_row)

        user_map = {}
        users = combo([], 'Wybrane konto')
        roles = combo([('Komisja rekrutacyjna', 'commission'), ('Administrator', 'admin')], 'Nowa rola pracownika')

        def populate_users(items):
            selection = search_state.get('selected')
            user_map.clear()
            users.blockSignals(True)
            users.clear()
            for u in items:
                user_map[u['id']] = u
                suffix = ' · 2FA' if u.get('totp_enabled') else ''
                if not u.get('is_active', True):
                    suffix += ' · zablokowane'
                users.addItem(f"{u['email']} • {u['first_name']} {u['last_name']} ({u['role_label']}{suffix})", u['id'])
            if selection is not None and users.findData(selection) >= 0:
                users.setCurrentIndex(users.findData(selection))
            users.blockSignals(False)
            update_rescue_buttons()

        def search_users():
            from urllib.parse import quote
            if not isValid(user_search):
                return
            q = user_search.text().strip()
            search_state['query'] = q
            path = f'/users?q={quote(q)}' if q else '/users'
            self.run(lambda: self.client.request(path), lambda items: populate_users(items) if isValid(users) else None, 'Wyszukiwanie kont…')

        search_btn.clicked.connect(search_users)
        user_search.returnPressed.connect(search_users)

        role_row = box(horizontal=True, spacing=8)
        role_row.addWidget(users, 2)
        role_row.addWidget(roles, 1)
        role_btn = button('Zmień rolę', lambda: self.mutate({'action': 'role', 'user_id': users.currentData(), 'role': roles.currentData()}) if users.currentData() else None)
        role_row.addWidget(role_btn)
        l.addLayout(role_row)
        role_hint = label('', 11.5, MUTED, wrap=True)
        l.addWidget(role_hint)

        rescue_row = box(horizontal=True, spacing=8)
        def do_reset_recovery():
            uid = users.currentData()
            u = user_map.get(uid)
            if not u:
                return
            if QMessageBox.question(self, 'Nowy kod odzyskiwania',
                                    f"Wygenerować nowy jednorazowy kod odzyskiwania dla {u['email']}? Wszystkie aktywne sesje tego konta zostaną zakończone.") == QMessageBox.StandardButton.Yes:
                self.mutate({'action': 'admin_reset_recovery', 'user_id': uid},
                            done=lambda r: self.show_recovery(r['recovery_code']))

        def do_disable_totp():
            uid = users.currentData()
            u = user_map.get(uid)
            if not u:
                return
            if QMessageBox.question(self, 'Awaryjne wyłączenie 2FA',
                                    f"Wyłączyć weryfikację dwuetapową TOTP dla {u['email']} i zakończyć jego sesje?") == QMessageBox.StandardButton.Yes:
                self.mutate({'action': 'admin_disable_totp', 'user_id': uid},
                            done=lambda r: QMessageBox.information(self, '2FA wyłączone', f"Wyłączono TOTP dla {r['email']} i zakończono sesje ({r['revoked']})."))

        def do_revoke_sessions():
            uid = users.currentData()
            u = user_map.get(uid)
            if not u:
                return
            if QMessageBox.question(self, 'Wyloguj wszystkie sesje',
                                    f"Zakończyć wszystkie aktywne sesje webowe i desktopowe konta {u['email']}?") == QMessageBox.StandardButton.Yes:
                self.mutate({'action': 'admin_revoke_sessions', 'user_id': uid},
                            done=lambda r: QMessageBox.information(self, 'Sesje zakończone', f"Wylogowano sesje konta {r['email']}: {r['revoked']}."))

        reset_code_btn = button('Nowy kod odzyskiwania', do_reset_recovery, secondary=True)
        disable_totp_btn = button('Wyłącz 2FA (awaryjnie)', do_disable_totp, secondary=True)
        revoke_btn = button('Wyloguj sesje konta', do_revoke_sessions, secondary=True)
        rescue_row.addWidget(reset_code_btn)
        rescue_row.addWidget(disable_totp_btn)
        rescue_row.addWidget(revoke_btn)
        rescue_row.addStretch()
        l.addLayout(rescue_row)

        def moderate(remove_only=False):
            account = user_map.get(users.currentData())
            if not account:
                return
            active = account.get('is_active', True)
            action = ('admin_remove_application' if remove_only else
                      'admin_block_account' if active else 'admin_unblock_account')
            title = ('Usuń lub wycofaj zgłoszenie' if remove_only else
                     'Zablokuj konto' if active else 'Odblokuj konto')

            def open_dialog(apps):
                if remove_only and not apps:
                    QMessageBox.information(self, title, 'To konto nie ma zgłoszeń w wybranej edycji.')
                    return
                d = dialog(self, title, account['email'], 560)
                if action == 'admin_block_account':
                    d.form.addWidget(label('Blokada kończy wszystkie sesje i uniemożliwia ponowne logowanie.', 13, MUTED, wrap=True))
                choices = None
                if apps:
                    rows = [(f"{a['name']} · {a['degree']} · {a['mode']} · {a['status']}", a['id']) for a in apps]
                    choices = combo(rows if remove_only else [('Zachowaj zgłoszenia', None)] + rows, 'Zgłoszenie')
                    d.form.addWidget(choices)
                    d.form.addWidget(label(
                        'Zgłoszenie z opublikowanej listy zostanie wycofane z bieżącego naboru. Zamknięte rozstrzygnięcia pozostają w archiwum.',
                        13, MUTED, wrap=True,
                    ))
                reason = field(d.form, 'Powód operacji')
                reason.setMaxLength(500)

                def save():
                    payload = {'action': action, 'user_id': account['id'], 'reason': reason.text()}
                    if choices is not None and choices.currentData() is not None:
                        payload['id'] = choices.currentData()
                    if 'id' in payload and QMessageBox.question(
                        d, title, 'Potwierdzasz usunięcie lub wycofanie wybranego zgłoszenia?',
                    ) != QMessageBox.StandardButton.Yes:
                        return

                    def completed(response):
                        messages = {'deleted': 'Zgłoszenie usunięte.', 'withdrawn': 'Zgłoszenie wycofane.'}
                        status = ('Konto zablokowane.' if action == 'admin_block_account' else
                                  'Konto odblokowane.' if action == 'admin_unblock_account' else '')
                        QMessageBox.information(self, title, ' '.join(filter(None, (status, messages.get(response.get('result'))))))

                    self.mutate(payload, d, done=completed)

                d.buttons.addWidget(button(title, save, danger=action != 'admin_unblock_account'))
                d.exec()

            if account['role'] == 'candidate' and action != 'admin_unblock_account':
                path = f"/users/{account['id']}/applications{self.campaign_query()}"
                self.run(lambda: self.client.request(path), open_dialog, 'Pobieranie zgłoszeń konta…')
            else:
                open_dialog([])

        moderation_row = box(horizontal=True, spacing=8)
        block_btn = button('Zablokuj konto…', moderate, danger=True)
        remove_app_btn = button('Usuń lub wycofaj zgłoszenie…', lambda: moderate(True), secondary=True)
        moderation_row.addWidget(block_btn)
        moderation_row.addWidget(remove_app_btn)
        moderation_row.addStretch()
        l.addLayout(moderation_row)

        def update_rescue_buttons():
            u = user_map.get(users.currentData())
            search_state['selected'] = users.currentData()
            # Reguły bezpieczeństwa: administrator nie modyfikuje własnego konta ani nie awansuje kandydata na pracownika.
            is_other = bool(u and u['id'] != self.data['user']['id'])
            is_staff = bool(u and u['role'] in ('commission', 'admin'))
            can_change_role = is_other and is_staff
            roles.setVisible(is_staff)
            role_btn.setVisible(is_staff)
            roles.setEnabled(can_change_role)
            role_btn.setEnabled(can_change_role)
            if is_staff:
                idx = roles.findData(u['role'])
                if idx >= 0:
                    roles.setCurrentIndex(idx)
            if not u:
                role_hint.setText('')
            elif not is_other:
                role_hint.setText('To jest Twoje aktualnie zalogowane konto — nie można zmienić jego roli ani zresetować go z tego miejsca.')
            elif not is_staff:
                role_hint.setText('Konto kandydata — nie można przekształcić go w pracownika uczelni. Poniżej utwórz osobne konto pracownika.')
            else:
                role_hint.setText('Konto pracownika — zmiana roli (Komisja ↔ Administrator) wyloguje jego aktywne sesje.')
            reset_code_btn.setEnabled(is_other)
            revoke_btn.setEnabled(is_other)
            disable_totp_btn.setEnabled(is_other and bool(u.get('totp_enabled')))
            block_btn.setEnabled(is_other)
            block_btn.setText('Odblokuj konto…' if u and not u.get('is_active', True) else 'Zablokuj konto…')
            remove_app_btn.setEnabled(is_other and u['role'] == 'candidate')

        users.currentIndexChanged.connect(update_rescue_buttons)
        if search_state.get('query'):
            QTimer.singleShot(0, search_users)
        else:
            populate_users(self.data['users'])
        acc_lay.addWidget(f)

        new_staff_card, new_staff = card(16)
        new_staff.addWidget(label('Nowe konto pracownika uczelni', 17, NAVY, True))
        new_staff.addWidget(label(
            'Załóż oddzielne konto dla członka komisji rekrutacyjnej (portal webowy) lub administratora (aplikacja desktopowa).',
            12, MUTED, wrap=True))
        staff_row1 = box(horizontal=True, spacing=8)
        st_first = QLineEdit()
        st_first.setPlaceholderText('Imię')
        st_first.setAccessibleName('Imię pracownika')
        st_last = QLineEdit()
        st_last.setPlaceholderText('Nazwisko')
        st_last.setAccessibleName('Nazwisko pracownika')
        st_role = combo([('Komisja rekrutacyjna', 'commission'), ('Administrator', 'admin')], 'Rola nowego pracownika')
        staff_row1.addWidget(st_first, 1)
        staff_row1.addWidget(st_last, 1)
        staff_row1.addWidget(st_role, 1)
        new_staff.addLayout(staff_row1)

        staff_row2 = box(horizontal=True, spacing=8)
        st_email = QLineEdit()
        st_email.setPlaceholderText('Adres e-mail (np. j.kowalski@pk.edu.pl)')
        st_email.setAccessibleName('Adres e-mail nowego pracownika')
        st_pass = QLineEdit()
        st_pass.setEchoMode(QLineEdit.EchoMode.Password)
        st_pass.setPlaceholderText('Hasło początkowe (min. 10 znaków)')
        st_pass.setAccessibleName('Hasło początkowe pracownika')
        def create_staff_account():
            payload = {
                'action': 'create_staff',
                'first_name': st_first.text().strip(),
                'last_name': st_last.text().strip(),
                'email': st_email.text().strip(),
                'password': st_pass.text(),
                'role': st_role.currentData(),
            }
            def on_created(res):
                if isValid(st_first):
                    st_first.clear()
                    st_last.clear()
                    st_email.clear()
                    st_pass.clear()
                self.show_recovery(res['recovery_code'])
            self.mutate(payload, done=on_created)
        staff_row2.addWidget(st_email, 2)
        staff_row2.addWidget(st_pass, 2)
        staff_row2.addWidget(button('Utwórz konto pracownika', create_staff_account))
        new_staff.addLayout(staff_row2)
        acc_lay.addWidget(new_staff_card)

        own_sec_card, own_sec = card(16)
        own_row = box(horizontal=True, spacing=12)
        own_col = box(spacing=2)
        own_col.addWidget(label('Ustawienia mojego konta', 15, NAVY, True))
        own_row.addLayout(own_col, 1)
        own_row.addWidget(button('Wygląd…', self.appearance_dialog, secondary=True))
        own_row.addWidget(button('Ustawienia 2FA…', self.security, secondary=True))
        own_row.addWidget(button('Zmień hasło…', self.change_password_dialog, secondary=True))
        own_sec.addLayout(own_row)
        acc_lay.addWidget(own_sec_card)
        tabs.addTab(acc_tab, 'Konta i pomoc')

        # --- Zakładka: Treści i katalog ---
        content_tab, content_lay = make_tab()
        from .content_admin import build_content_admin_tab
        build_content_admin_tab(self, content_lay)
        tabs.addTab(content_tab, 'Treści i katalog')

        # --- Zakładka: Kopie i audyt ---
        bk_tab, bk_lay = make_tab()
        bk_card, bk_box = card(18)
        bk_row = box(horizontal=True, spacing=12)
        bk_info = box(spacing=3)
        bk_info.addWidget(label('Kopia zapasowa bazy i dokumentów', 18, NAVY, True))
        bk_info.addWidget(label('Zapisuje pełny zrzut PostgreSQL, prywatne załączniki oraz manifest sum kontrolnych SHA-256.', 12, MUTED, wrap=True))
        bk_row.addLayout(bk_info, 1)
        bk_row.addWidget(button('Utwórz kopię (ZIP)…', self.backup))
        bk_box.addLayout(bk_row)
        bk_lay.addWidget(bk_card)

        audit_card, audit_layout = card()
        audit_layout.addWidget(label('Dziennik audytu', 18, bold=True))
        audit_filter = QLineEdit()
        audit_filter.setPlaceholderText('Filtruj dziennik audytu (operacja, wykonawca, obiekt)…')
        audit_filter.setAccessibleName('Filtr dziennika audytu')
        audit_layout.addWidget(audit_filter)
        events = self.data.get('audit', [])
        audit_table = table(['Czas', 'Operacja', 'Wykonawca', 'Obiekt'], [], 1)
        audit_table.setMinimumHeight(300)
        audit_layout.addWidget(audit_table)

        def render_audit():
            needle = audit_filter.text().strip().casefold()
            rows = [[date(a['created_at']), a['action'], a['actor__email'] or 'System', str(a['entity'])]
                    for a in events
                    if not needle or needle in f"{a['action']} {a['actor__email'] or 'System'} {a['entity']}".casefold()]
            audit_table.setRowCount(len(rows))
            for i, row_vals in enumerate(rows):
                for j, val in enumerate(row_vals):
                    audit_table.setItem(i, j, QTableWidgetItem(str(val)))

        audit_filter.textChanged.connect(render_audit)
        render_audit()
        bk_lay.addWidget(audit_card)
        tabs.addTab(bk_tab, 'Kopie i audyt')

        saved_tab = self.filters.get('admin_tab')
        if saved_tab:
            for idx in range(tabs.count()):
                if tabs.tabText(idx) == saved_tab:
                    tabs.setCurrentIndex(idx)
                    break
        tabs.currentChanged.connect(lambda idx: self.filters.__setitem__('admin_tab', tabs.tabText(idx)))

        self.content.addWidget(tabs)
        self.content.addStretch()
