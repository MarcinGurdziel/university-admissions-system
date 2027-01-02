"""Podstrony informacyjne uczelni (Odkryj PK, Życie na PK), katalog kierunków oraz konfigurator ofert.

Moduł dostarcza administratorowi i komisji widok katalogu studiów z filtrowaniem, publikacją list
i tworzeniem nowych ofert, a także podgląd oraz kontekstową edycję CMS stron wizerunkowych portalu.
Współpracuje z głównym oknem (app.py), formularzem warunków (offer_form.py) i oknami CMS (cms_dialogs.py).
"""
from copy import deepcopy
from decimal import Decimal
from html import escape

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QLineEdit, QMessageBox, QTextEdit, QWidget

from portable import ROOT
from .media import load_editorial_pixmap
from .pages import DEGREES, date, dialog
from admissions.content import (CAMPUS_CARDS, CAMPUS_MAP, CAMPUS_URL, DISCOVERY_CARDS,
                                 FACULTY_IMAGES, FEES_URL, IMAGES, INFORMATOR_URL,
                                 PG_SOURCE, PROGRAMME_STORIES, SYLLABUS_URL)
from .visuals import tint, wr_formula
from .widgets import MUTED, NAVY, box, button, card, chip, combo, field, label, line_icon
from .offer_form import OfferTerms
from .programme_marks import ProgrammeMark


def website(text, url):
    """Tworzy przycisk z ikoną linku zewnętrznego otwierający podany adres w domyślnej przeglądarce."""
    link = button(text, lambda: QDesktopServices.openUrl(QUrl(url)), secondary=True)
    link.setIcon(line_icon('external', NAVY))
    return link


def credit_label(text, url=''):
    """Tworzy dyskretną etykietę z autorstwem zdjęcia (opcjonalnie jako klikalny link do źródła)."""
    item = label('', 10, MUTED)
    if not text:
        item.hide()
        return item
    if url:
        item.setTextFormat(Qt.TextFormat.RichText)
        item.setText(f'<a href="{escape(url)}">{escape(text)}</a>')
        item.setOpenExternalLinks(True)
        item.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    else:
        item.setText(text)
    return item


def image_credit(file):
    """Zwraca gotową etykietę atrybucji dla wbudowanego pliku graficznego ze słownika IMAGES."""
    credit, url = IMAGES.get(file, ('', ''))
    return credit_label(credit, url)


class PhotoHero(QFrame):
    """Baner nagłówkowy ze zdjęciem w tle, gradientem czytelności oraz przyciskami akcji."""

    def __init__(self, title, subtitle, photo, actions, height=260, accent=NAVY, client=None):
        super().__init__()
        self.photo = load_editorial_pixmap(client, photo, 'kampus-pk.jpg')
        self.accent = QColor(accent)
        self.accent.setAlpha(83)
        self.setMinimumHeight(height)
        outer = box(self, margins=26)
        self.panel = QWidget()
        text = box(self.panel, spacing=12)
        text.addWidget(label(title, 32, 'white', True, True))
        text.addWidget(label(subtitle, 15, '#E3EDF8', wrap=True))
        if actions:
            row = box(horizontal=True)
            for action in actions:
                row.addWidget(action)
            row.addStretch()
            text.addLayout(row)
        columns = box(horizontal=True, spacing=0)
        columns.addWidget(self.panel, 56)
        columns.addStretch(44)
        outer.addStretch(1)
        outer.addLayout(columns)
        outer.addStretch(1)

    def paintEvent(self, event):
        """Rysuje zaokrąglony baner ze zdjęciem po prawej i gradientem gwarantującym kontrast napisów."""
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(area, 16, 16)
        painter.setClipPath(clip)
        painter.fillRect(area, QColor('#062B55'))
        if not self.photo.isNull():
            picture = QRectF(area.width() * .31, 0, area.width() * .69, area.height())
            scale = max(picture.width() / self.photo.width(), picture.height() / self.photo.height())
            width = picture.width() / scale
            height = picture.height() / scale
            source = QRectF((self.photo.width() - width) / 2, (self.photo.height() - height) / 2, width, height)
            painter.drawPixmap(picture, self.photo, source)
        gradient = QLinearGradient(0, 0, area.width(), 0)
        gradient.setColorAt(.31, QColor('#062B55'))
        gradient.setColorAt(.5, QColor(6, 43, 85, 232))
        gradient.setColorAt(.8, QColor(6, 43, 85, 25))
        gradient.setColorAt(1, self.accent)
        painter.fillRect(area, gradient)
        painter.end()


class DiscoveryPages:
    """Miksin podstron prezentujących ofertę studiów, treści redakcyjne i kontekstowy pasek CMS."""

    def _cms_toolbar(self, section_key, page_label, *, allow_add_card=True):
        """Renderuje pasek przełączania trybu edycji CMS widoczny wyłącznie dla administratora."""
        if self.role != 'admin':
            return
        from .cms_dialogs import open_guide_card_dialog, open_guide_links_dialog, open_hero_edit_dialog
        bar = QFrame()
        bar.setObjectName('cmsBar')
        editing = bool(getattr(self, 'cms_edit_mode', False))
        bar.setProperty('editing', editing)
        row = box(bar, horizontal=True, margins=10, spacing=8)
        row.addWidget(chip('TRYB EDYCJI AKTYWNY' if editing else f'PODGLĄD PORTALU · {page_label.upper()}',
                           NAVY if editing else MUTED, '#D8E8FA' if editing else '#EAEFF5'))
        row.addStretch()

        def flip():
            self.cms_edit_mode = not bool(getattr(self, 'cms_edit_mode', False))
            self.navigate(self.current)

        if editing:
            row.addWidget(button('Edytuj baner i zdjęcie', lambda: open_hero_edit_dialog(self, section_key), secondary=True))
            row.addWidget(button('Edytuj linki', lambda: open_guide_links_dialog(self, section_key), secondary=True))
            if allow_add_card:
                row.addWidget(button('+ Dodaj kartę', lambda: open_guide_card_dialog(self, section_key), secondary=True))
            def reset_sec():
                if QMessageBox.question(self, 'Przywróć domyślne', f'Przywrócić domyślną treść i grafiki dla strony „{page_label}”?') == QMessageBox.StandardButton.Yes:
                    self.mutate({'action': 'admin_reset_editorial', 'section': section_key})
            row.addWidget(button('Przywróć domyślne', reset_sec, secondary=True))
            row.addWidget(button('Zakończ edycję', flip))
        else:
            row.addWidget(button('Edytuj tę stronę', flip))
        self.content.addWidget(bar)

    def _move_guide_card(self, section_key, idx, delta):
        data = deepcopy(self.editorial_data()[section_key])
        cards = data['cards']
        new_idx = idx + delta
        if not (0 <= new_idx < len(cards)):
            return
        cards[idx], cards[new_idx] = cards[new_idx], cards[idx]
        self.mutate({'action': 'admin_update_editorial', 'section': section_key, 'payload': data})

    def _delete_guide_card(self, section_key, idx):
        data = deepcopy(self.editorial_data()[section_key])
        if len(data['cards']) <= 1:
            QMessageBox.information(self, 'Usuwanie karty', 'Na stronie musi pozostać co najmniej jedna karta.')
            return
        title = data['cards'][idx].get('title', 'karta')
        if QMessageBox.question(self, 'Usuń kartę', f'Usunąć kartę „{title}”?') != QMessageBox.StandardButton.Yes:
            return
        data['cards'].pop(idx)
        self.mutate({'action': 'admin_update_editorial', 'section': section_key, 'payload': data})

    def discovery_hero(self, hero_data, actions):
        """Wstawia u góry podstrony baner zdjęciowy PhotoHero wraz z ewentualnym podpisem autora."""
        img = hero_data.get('image') or 'kampus-pk.jpg'
        hero = PhotoHero(hero_data.get('title', ''), hero_data.get('subtitle', ''), img, actions, 244, client=self.client)
        hero.setFixedHeight(244)
        self.content.addWidget(hero)
        cred = credit_label(hero_data.get('credit_text', ''), hero_data.get('credit_url', ''))
        if hero_data.get('credit_text'):
            self.content.addWidget(cred)

    def page_discover(self):
        """Renderuje stronę „Odkryj PK” z linkami planowania studiów, kartami i paskiem edycji CMS."""
        disc = self.editorial_data()['discover']
        dlinks = disc['links']
        self._cms_toolbar('discover', 'Odkryj PK')
        self.discovery_hero(
            disc.get('hero') or {
                'title': 'Zaprojektuj swoją przyszłość na PK',
                'subtitle': 'Sprawdź, co możesz tworzyć na studiach technicznych w Krakowie i gdzie rozwijać własne projekty.',
                'image': 'kampus-pk.jpg',
                'credit_text': IMAGES['kampus-pk.jpg'][0],
                'credit_url': IMAGES['kampus-pk.jpg'][1],
            },
            [button('Przeglądaj kierunki', lambda: self.navigate('catalog'), secondary=True)],
        )
        materials, row = card(18)
        row.addWidget(label('Zaplanuj studia', 20, NAVY, True))
        links = box(horizontal=True)
        for title, url in [('Informator 2027/28', dlinks['informator_url']),
                           ('Programy i sylabusy', dlinks['syllabus_url']),
                           ('Oferta podyplomowa', dlinks['pg_source'])]:
            links.addWidget(website(title, url), 1)
        row.addLayout(links)
        self.content.addWidget(materials)
        self.content.addWidget(button('Poznaj wykładowców i ich specjalizacje', lambda:self.navigate('lecturers'), secondary=True))
        self.content.addWidget(label('Poza zajęciami', 22, NAVY, True))
        cards = [(c['title'], c['description'], c['action'], c['url']) for c in disc['cards']]
        self.resource_cards(cards, section_key='discover')
        self.content.addWidget(button('Poznaj życie na PK', lambda: self.navigate('campus'), secondary=True))
        self.content.addStretch()

    def page_campus(self):
        """Renderuje stronę „Życie na PK” prezentującą kampusy, organizacje i wsparcie dla studentów."""
        camp = self.editorial_data()['campus']
        clinks = camp['links']
        self._cms_toolbar('campus', 'Życie na PK')
        self.discovery_hero(
            camp.get('hero') or {
                'title': 'Życie na PK',
                'subtitle': 'Znajdź swoje miejsce na kampusie, wejdź do zespołu projektowego i zobacz dostępne wsparcie.',
                'image': 'kampus-pk.jpg',
                'credit_text': IMAGES['kampus-pk.jpg'][0],
                'credit_url': IMAGES['kampus-pk.jpg'][1],
            },
            [website('Kampusy Politechniki', clinks['campus_url']), website('Mapa', clinks['campus_map'])],
        )
        cards = [(c['title'], c['description'], c['action'], c['url']) for c in camp['cards']]
        self.resource_cards(cards, section_key='campus')
        self.content.addStretch()

    def page_krakow(self):
        """Renderuje przewodnik „Poznaj Kraków” z obsługą edycji CMS dla administratora."""
        from .krakow import show_krakow
        show_krakow(self.content, self.editorial_data()['krakow'],
                    client=self.client, admin_host=self if self.role == 'admin' else None)

    def page_lecturers(self):
        """Renderuje interaktywną stronę „Poznaj wykładowców” z mapą prowadzących i tematów badań."""
        from .lecturers import LecturerExplorer
        self.content.addWidget(LecturerExplorer(
            self.editorial_data()['lecturers'],
            client=self.client, admin_host=self if self.role == 'admin' else None,
        ))
        self.content.addStretch()

    def resource_cards(self, items, section_key=None):
        """Układa karty informacyjne w dwukolumnową siatkę z opcjonalnymi przyciskami edycji CMS."""
        styles = [('discover', '#007CAD'), ('housing', '#147D69'), ('campus', '#714696'),
                  ('profile', '#955C19'), ('applications', '#A3236C'), ('external', '#1B609B')]
        editing = bool(section_key and self.role == 'admin' and getattr(self, 'cms_edit_mode', False))
        if editing:
            from .cms_dialogs import open_guide_card_dialog
        for start in range(0, len(items), 2):
            row = box(horizontal=True, spacing=16)
            for i, (title, description, action, url) in enumerate(items[start:start + 2], start):
                icon, accent = styles[i % len(styles)]
                panel, body = card(18)
                panel.setStyleSheet(f'QFrame#card {{ border-left:4px solid {accent}; }}')
                heading = box(horizontal=True)
                mark = label('')
                mark.setPixmap(line_icon(icon, accent).pixmap(24, 24))
                heading.addWidget(mark)
                heading.addWidget(label(title, 19, NAVY, True, True), 1)
                body.addLayout(heading)
                body.addWidget(label(description, 14, MUTED, wrap=True))
                body.addStretch()
                if editing:
                    ctrl = box(horizontal=True, spacing=6)
                    ctrl.addWidget(website(action, url), 1)
                    b_up = button('‹', lambda _=False, sk=section_key, idx=i: self._move_guide_card(sk, idx, -1), secondary=True)
                    b_dn = button('›', lambda _=False, sk=section_key, idx=i: self._move_guide_card(sk, idx, 1), secondary=True)
                    b_up.setToolTip('Przesuń wcześniej'); b_dn.setToolTip('Przesuń później')
                    b_up.setProperty('compact', True); b_dn.setProperty('compact', True)
                    b_up.setFixedWidth(34); b_dn.setFixedWidth(34)
                    b_up.setEnabled(i > 0); b_dn.setEnabled(i < len(items) - 1)
                    b_ed = button('Edytuj', lambda _=False, sk=section_key, idx=i: open_guide_card_dialog(self, sk, idx), secondary=True)
                    b_del = button('Usuń', lambda _=False, sk=section_key, idx=i: self._delete_guide_card(sk, idx), danger=True)
                    for b in (b_up, b_dn, b_ed, b_del):
                        ctrl.addWidget(b)
                    body.addLayout(ctrl)
                else:
                    body.addWidget(website(action, url))
                row.addWidget(panel, 1)
            self.content.addLayout(row)

    def page_catalog(self):
        """Buduje wyszukiwarkę i responsywną siatkę kierunków z filtrami stopnia, trybu oraz wydziału."""
        staff = self.role in ['admin', 'commission']
        self.batch_publish_button = None
        trailing = None
        if staff:
            trailing = box(horizontal=True, spacing=8)
            trailing.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            if self.data.get('can_create_offer'):
                trailing.addWidget(button('Dodaj ofertę studiów', self.new_offer))
            self.batch_publish_button = button('Opublikuj gotowe listy…', self.select_publications, secondary=True)
            trailing.addWidget(self.batch_publish_button)
        self.title('Kierunki i listy' if staff else 'Znajdź swój kierunek',
                   'Wybierz kierunek, aby zobaczyć stan listy dla danego trybu i stopnia.' if staff else
                   'Zobacz, czego możesz się nauczyć i gdzie wykorzystać te umiejętności. Wybierz stopień, wydział lub tryb.',
                   trailing=trailing)
        saved = self.filters.get('catalog', {})
        row = box(horizontal=True)
        self.search = QLineEdit(saved.get('search', ''))
        self.search.setPlaceholderText('Szukaj kierunku…')
        self.search.setAccessibleName('Szukaj kierunku')
        self.degree_filter = combo(DEGREES, 'Stopień studiów')
        self.mode_filter = combo([('Każdy tryb', ''), ('Stacjonarne', 'S'), ('Niestacjonarne', 'N')], 'Tryb studiów')
        faculties = {o['faculty']: o['faculty_name'] for o in self.offers}
        self.faculty_filter = combo([('Wszystkie wydziały', '')] + [(f, f) for f in sorted(faculties)], 'Wydział')
        row.addWidget(self.search, 2)
        for key, item in [('degree', self.degree_filter), ('mode', self.mode_filter), ('faculty', self.faculty_filter)]:
            item.setCurrentIndex(max(0, item.findData(saved.get(key))))
            row.addWidget(item, 1)
        self.content.addLayout(row)
        self.catalog_count = label('', 12, MUTED, wrap=True)
        self.content.addWidget(self.catalog_count)
        container = QWidget()
        self.grid = QGridLayout(container)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(16)
        self.content.addWidget(container)
        self.content.addStretch()
        self.search.textChanged.connect(self.render_catalog)
        for item in [self.degree_filter, self.mode_filter, self.faculty_filter]:
            item.currentIndexChanged.connect(self.render_catalog)
        self.render_catalog()

    def render_catalog(self):
        """Filtruje listę ofert, grupuje tryby (stacjonarne/niestacjonarne) na wspólnych kartach i rysuje siatkę."""
        filters = {'search': self.search.text(), 'degree': self.degree_filter.currentData(),
                   'mode': self.mode_filter.currentData(), 'faculty': self.faculty_filter.currentData()}
        self.filters['catalog'] = filters
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.visible_offers = [o for o in self.offers if o['degree'] == filters['degree']
                               and (not filters['mode'] or o['mode'] == filters['mode'])
                               and (not filters['faculty'] or filters['faculty'] in [o['faculty']] + o['partners'])
                               and filters['search'].strip().casefold() in o['name'].casefold()]
        groups = {}
        for o in self.visible_offers:
            groups.setdefault((o['program_id'], o['degree']), []).append(o)
        staff = self.role in ['commission', 'admin']
        count = sum(o['publication_phase'] == 'ready' for o in self.visible_offers)
        self.catalog_count.setText(f'Kierunki: {len(groups)}  ·  Tryby: {len(self.visible_offers)}'
                                   + (f'  ·  Listy gotowe: {count}' if staff else ''))
        if self.batch_publish_button:
            self.batch_publish_button.setEnabled(bool(count))
            self.batch_publish_button.setToolTip('Listy pojawią się po zamknięciu zapisów i weryfikacji dokumentów.' if not count else '')
        cols = 3 if self.width() >= 1490 else 2
        for i, variants in enumerate(groups.values()):
            o = next((v for v in variants if v['mode'] == 'S'), variants[0])
            frame, content = card(18)
            frame.setStyleSheet(f"QFrame#card {{border-top:5px solid {o['color']};}}")
            heading = box(horizontal=True)
            titles = box(spacing=6)
            titles.addWidget(chip(o['faculty'] + (' + ' + ', '.join(o['partners']) if o['partners'] else ''), NAVY, tint(o['color'])))
            titles.addWidget(label(o['name'], 22, NAVY, True, True))
            titles.addWidget(label(o['faculty_name'], 12, MUTED, wrap=True))
            heading.addLayout(titles, 1)
            heading.addWidget(ProgrammeMark(o), 0, Qt.AlignmentFlag.AlignTop)
            content.addLayout(heading)
            modes = box(horizontal=True, spacing=6)
            for variant in sorted(variants, key=lambda v: v['mode'] != 'S'):
                modes.addWidget(chip(variant['mode_label']))
            modes.addStretch()
            content.addLayout(modes)
            content.addStretch()
            if staff:
                for variant in variants:
                    content.addWidget(label(f"{variant['mode_label']} · {variant['publication_message']}", 12, MUTED, wrap=True))
            else:
                story = o.get('story') or {}
                pitch = story.get('lead') or PROGRAMME_STORIES.get(o['name'], (o['description'], '', ''))[0]
                content.addWidget(label(pitch, 13, wrap=True))
            if self.role == 'admin':
                from .cms_dialogs import open_program_edit_dialog
                act_row = box(horizontal=True, spacing=8)
                act_row.addWidget(button('Otwórz listy  →', lambda checked=False, offer=o: self.offer_dialog(offer), secondary=True), 1)
                act_row.addWidget(button('Edytuj kierunek', lambda checked=False, pid=o['program_id']: open_program_edit_dialog(self, pid), secondary=True))
                content.addLayout(act_row)
            else:
                content.addWidget(button('Otwórz listy  →' if staff else 'Poznaj kierunek  →',
                                         lambda checked=False, offer=o: self.offer_dialog(offer), secondary=True))
            self.grid.addWidget(frame, i // cols, i % cols)
        for col in range(cols):
            self.grid.setColumnStretch(col, 1)
        if not groups:
            self.grid.addWidget(label('Brak kierunków pasujących do filtrów.', 16, MUTED), 0, 0)

    def offer_dialog(self, offer):
        """Otwiera okno szczegółów kierunku z przełącznikiem trybów (widok kandydata lub panel komisji)."""
        staff = self.role in ['commission', 'admin']
        d = dialog(self, offer['name'], offer['faculty_name'] + ' · ' + offer['degree_label'], 890, accent=offer['color'])
        variants = [o for o in self.offers if (o['program_id'], o['degree']) == (offer['program_id'], offer['degree'])]
        chooser = combo([(o['mode_label'], o['id']) for o in sorted(variants, key=lambda o: o['mode'] != 'S')], 'Tryb studiów')
        chooser.setCurrentIndex(chooser.findData(offer['id']))
        chooser.setVisible(len(variants) > 1)
        variant_row = box(horizontal=True)
        variant_row.addWidget(label('Tryb studiów' if len(variants) > 1 else offer['mode_label'], 13, NAVY, True))
        variant_row.addWidget(chooser, 1)
        d.form.addLayout(variant_row)
        content = QWidget()
        layout = box(content, spacing=14)
        d.form.addWidget(content)
        actions = QWidget()
        row = box(actions, horizontal=True, spacing=8)
        d.buttons.addWidget(actions)

        def render():
            for area in [layout, row]:
                while area.count():
                    widget = area.takeAt(0).widget()
                    widget.hide()
                    widget.deleteLater()
            o = next(v for v in variants if v['id'] == chooser.currentData())
            if staff:
                self.staff_offer(d, o, layout, row)
            else:
                self.describe_offer(d, o, layout, row)

        chooser.currentIndexChanged.connect(render)
        render()
        d.resize(890, 780)
        d.exec()

    def describe_offer(self, d, o, layout, actions):
        """Wypełnia okno szczegółów kierunku treściami dla kandydata (opis, czesne, przycisk złożenia zgłoszenia)."""
        story = o.get('story')
        if isinstance(story, dict) and any(story.get(k) for k in ('lead', 'project', 'career')):
            pitch = story.get('lead') or o['description']
            project = story.get('project', '')
            career = story.get('career', '')
        else:
            pitch, project, career = PROGRAMME_STORIES.get(o['name'], (o['description'], '', ''))
        dlinks = self.editorial_data()['discover']['links']
        image = o.get('image') or FACULTY_IMAGES.get(o['faculty'], 'kampus-pk.jpg')
        title = {'I': 'Czego się nauczysz?', 'II': 'Rozwiń swój warsztat', 'PG': 'Czego możesz użyć w pracy?'}[o['degree']]
        layout.addWidget(PhotoHero(title, pitch, image, [], 200, accent=o['color'], client=self.client))
        if image in IMAGES:
            layout.addWidget(image_credit(image))
        panel, body = card(16)
        if project:
            body.addWidget(label('Przykład zadania', 16, NAVY, True))
            body.addWidget(label(project, 14, wrap=True))
            body.addWidget(label('Gdzie przydadzą się te umiejętności?', 16, NAVY, True))
            body.addWidget(label(career, 14, MUTED, wrap=True))
        tuition = o['tuition_per_semester']
        if tuition is not None:
            integer, cents = f'{Decimal(tuition):,.2f}'.split('.')
            value = integer.replace(',', '\u202f') + ',' + cents
            body.addWidget(chip(f'Czesne przykładowe · {value} zł / semestr'))
        body.addWidget(website('Oferta studiów podyplomowych PK' if o['degree'] == 'PG' else 'Sylabusy i plan studiów PK',
                               dlinks['pg_source'] if o['degree'] == 'PG' else dlinks['syllabus_url']))
        if o['illustrative']:
            body.addWidget(label('Przykładowy program studiów.', 12, MUTED))
        layout.addWidget(panel)
        if o['state'] == 'canceled':
            layout.addWidget(chip(o['state_label'], '#A73535', '#FFF3F2'))
        if self.role == 'candidate':
            existing = next((a for a in self.data['applications'] if a['offer_id'] == o['id']), None)
            if o['open']:
                layout.addWidget(label(f"Zgłoszenia do {date(o['application_end'])}", 13, MUTED))
            elif not existing:
                layout.addWidget(label(o['block_reason'], 13, MUTED, wrap=True))
            if existing:
                actions.addWidget(button('Moje zgłoszenie', lambda: (d.accept(), self.application_dialog(existing))))
            elif o['open']:
                def apply():
                    self.current = 'applications'
                    self.mutate({'action': 'create_application', 'offer_id': o['id']}, d)
                actions.addWidget(button('Utwórz zgłoszenie', apply))
        actions.insertWidget(0, button('Zasady rekrutacji', lambda: self.admission_rules(d, o), secondary=True))

    def staff_offer(self, d, o, layout, actions):
        """Wypełnia okno szczegółów kierunku panelem pracownika: statystyki, konfiguracja warunków i publikacja list."""
        panel, body = card(18)
        body.addWidget(chip(o['publication_message'], NAVY, tint(o['color'])) if len(o['publication_message']) < 60
                       else label(o['publication_message'], 15, NAVY, True, True))
        summary = box(horizontal=True)
        for title, value in [('Do weryfikacji', o['pending_review']),
                             ('Oczekują na potwierdzenie', o['awaiting_confirmation']),
                             ('Potwierdzone miejsca', o['confirmed'])]:
            metric, content = card(12)
            content.addWidget(label(title, 12, MUTED, wrap=True))
            content.addWidget(label(value, 27, NAVY, True))
            summary.addWidget(metric, 1)
        body.addLayout(summary)
        if not o['configurable']:
            body.addWidget(label(f"Limit miejsc: {o['capacity']} · Minimum uruchomienia: {o['minimum']} · {o['state_label']}", 13, MUTED,
                                 wrap=True))
        if o['round_end']:
            body.addWidget(label(f"Potwierdzanie miejsca do {date(o['round_end'])}", 13, MUTED, wrap=True))
        if o['threatened']:
            body.addWidget(label('Mało aktywnych kandydatów w stosunku do minimum uruchomienia.', 13, '#996020', wrap=True))
        layout.addWidget(panel)
        if o['configurable']:
            settings, fields = card(18)
            fields.addWidget(label('Warunki oferty', 19, NAVY, True))
            fields.addWidget(label('Zapisz warunki przed rozpoczęciem pierwszej tury i wpłynięciem zgłoszeń.', 13, MUTED, wrap=True))
            terms = OfferTerms(self.data, o)
            terms.set_variant(o['degree'], o['mode'])
            fields.addWidget(terms)
            fields.addWidget(button('Zapisz warunki oferty', lambda: self.mutate(
                {'action': 'configure_offer', 'offer_id': o['id'], **terms.values()}, d,
                done=lambda _: self.statusBar().showMessage('Zapisano warunki oferty.', 6000))))
            layout.addWidget(settings)
        else:
            actions.addWidget(button('Zasady i opłaty', lambda: self.admission_rules(d, o), secondary=True))
        actions.addWidget(button('Ranking na żywo', lambda: self.ranking_dialog(o), secondary=True))
        actions.addWidget(button('Opublikowane listy', lambda: self.publication_dialog(o), secondary=True))
        if o['publication_phase'] == 'ready':
            actions.addWidget(button('Opublikuj wyniki', lambda: self.mutate(
                {'action': 'publish', 'offer_id': o['id'], 'expected_round': o['round']}, d)))

    def new_offer(self):
        """Otwiera formularz tworzenia nowej oferty studiów (dostępny przed rozpoczęciem pierwszej tury)."""
        campaign = self.data['campaign']
        # Nowe oferty można dodawać wyłącznie dla tych stopni, których 1. tura jeszcze nie wystartowała.
        eligible = {r['degree'] for r in campaign['rounds'] if r['number'] == 1 and r['start'] > campaign['now']}
        d = dialog(self, 'Dodaj ofertę studiów', 'Wybierz wydział i zdefiniuj warunki dla stopnia i trybu.', 790)
        name = field(d.form, 'Nazwa kierunku')
        faculty = combo([(f["name"], f['id']) for f in self.data['faculties']], 'Wydział')
        degree = combo([entry for entry in DEGREES if entry[1] in eligible], 'Stopień studiów')
        mode = combo([('Stacjonarne', 'S'), ('Niestacjonarne', 'N')], 'Tryb studiów')
        for title, control in [('Wydział', faculty), ('Stopień studiów', degree), ('Tryb studiów', mode)]:
            d.form.addWidget(label(title, 12, MUTED, True))
            d.form.addWidget(control)
        description = QTextEdit()
        description.setPlaceholderText('Opis nowego kierunku dla kandydatów')
        description.setMaximumHeight(92)
        d.form.addWidget(description)
        terms = OfferTerms(self.data)
        d.form.addWidget(terms)

        def select_degree():
            postgraduate = degree.currentData() == 'PG'
            if postgraduate:
                mode.setCurrentIndex(mode.findData('N'))
            mode.setEnabled(not postgraduate)
            terms.minimum.setText('20' if degree.currentData() == 'I' else '10')
            terms.set_variant(degree.currentData(), mode.currentData())

        degree.currentIndexChanged.connect(select_degree)
        mode.currentIndexChanged.connect(lambda: terms.set_variant(degree.currentData(), mode.currentData()))
        select_degree()
        d.buttons.addWidget(button('Utwórz ofertę', lambda: self.mutate({
            'action': 'create_offer', 'campaign_id': campaign['id'], 'faculty_id': faculty.currentData(),
            'name': name.text(), 'description': description.toPlainText(), 'degree': degree.currentData(),
            'mode': mode.currentData(), **terms.values()}, d)))
        d.resize(790, 790)
        d.exec()

    def admission_rules(self, parent, o):
        """Wyświetla okno z pełnymi zasadami rekrutacji: opłatami, wzorem WR oraz listą wymaganych przedmiotów."""
        d = dialog(parent, 'Zasady rekrutacji', f"{o['name']} · {o['degree_label']} · {o['mode_label']}", 770, accent=o['color'])
        fees, terms = card(16)
        terms.addWidget(label('Opłaty w tej edycji', 18, NAVY, True))
        amounts = box(horizontal=True)
        entries = [('Opłata rekrutacyjna', o['fee'])]
        if o['tuition_per_semester'] is not None:
            entries.append(('Czesne za semestr', o['tuition_per_semester']))
        for title, value in entries:
            col = box(spacing=3)
            col.addWidget(label(title, 12, MUTED, wrap=True))
            col.addWidget(label(f"{value.replace('.', ',')} zł", 21, NAVY, True))
            amounts.addLayout(col, 1)
        terms.addLayout(amounts)
        d.form.addWidget(fees)
        score, factors = card(16)
        factors.addWidget(label('Jak powstaje ranking?', 18, NAVY, True))
        if o['degree'] == 'I':
            factors.addWidget(wr_formula())
            for text in ['M – matematyka na poziomie podstawowym',
                         'P₁, P₂ – wyniki z dwóch dopuszczonych przedmiotów lub kwalifikacji',
                         'D – premia za udokumentowane osiągnięcie']:
                factors.addWidget(label(text, 13, MUTED, wrap=True))
        elif o['degree'] == 'II':
            factors.addWidget(label('W rankingu liczy się średnia ze studiów I stopnia.', 15, NAVY, True, True))
        else:
            factors.addWidget(label('Zgłoszenia z dyplomem są porządkowane według kolejności złożenia.', 15, NAVY, True, True))
        d.form.addWidget(score)
        evidence, required = card(16)
        required.addWidget(label('Przedmioty i dokumenty' if o['degree'] == 'I' else 'Dokumenty', 18, NAVY, True))
        if o['degree'] == 'I':
            for title, items in [('Dopuszczone rozszerzenia', o['subjects']), ('Kwalifikacje technika', o['professions'])]:
                if items:
                    required.addWidget(label(title, 13, NAVY, True))
                    required.addWidget(label(' · '.join(items), 13, MUTED, wrap=True))
            required.addWidget(label('Do profilu dodaj świadectwo maturalne.', 13, MUTED, wrap=True))
        else:
            required.addWidget(label('Do profilu dodaj dyplom ukończenia studiów.', 13, MUTED, wrap=True))
        if o['portfolio_required']:
            required.addWidget(label('Portfolio jest wymagane.', 13, NAVY, True))
        if o['portfolio_bonus']:
            required.addWidget(label('Wyróżnione portfolio podnosi P₂ do 100.', 13, MUTED))
        d.form.addWidget(evidence)
        fees_url = self.editorial_data()['discover']['links']['fees_url']
        d.buttons.insertWidget(1, website('Oficjalne opłaty PK', fees_url))
        d.resize(770, 760)
        d.exec()
