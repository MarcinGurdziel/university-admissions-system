"""Podstrona „Akademiki”: statystyki i konfiguracja domów studenckich oraz widok wniosku kandydata.

Administrator zarządza tu opisami i limitami miejsc w domach studenckich DS1–DS4 oraz obserwuje
mapę zasięgu przydziału. Obecnie z aplikacji desktopowej loguje się wyłącznie administrator
(kandydaci składają wnioski przez portal webowy), natomiast widok kandydata zawarty w tym module
pozostaje dla zachowania kompatybilności testów GUI oraz spójności z dokumentacją projektu.
"""
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QMessageBox, QProgressBar, QWidget

from .campus_map import CampusMap
from .discover import website
from .pages import date
from .theme import DARK_BORDER, DARK_PANEL, set_themed_style
from .widgets import MUTED, NAVY, box, button, card, chip, label

TEAL = '#147D69'


def km(value):
    """Formatuje odległość w kilometrach z polskim przecinkiem dziesiętnym (np. '12,40 km')."""
    return f'{float(value):.2f}'.replace('.', ',') + ' km'


class ResidenceIllustration(QWidget):
    """Prosta ilustracja wektorowa budynków osiedla studenckiego rysowana przez QPainter."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(126, 84)

    def paintEvent(self, event):
        """Rysuje minimalistyczną sylwetkę czterech domów studenckich osiedla w Czyżynach."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#CFE9EA'))
        painter.drawEllipse(QPointF(94, 32), 27, 27)
        for x, top, color in [(13, 35, '#6297AB'), (38, 18, '#214E74'),
                              (63, 29, '#337F8B'), (88, 40, '#719E87')]:
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(x, top, 21, 71 - top), 3, 3)
            painter.setBrush(QColor('#F2F8FC'))
            for y in range(top + 8, 63, 10):
                for dx in (5, 12):
                    painter.drawRoundedRect(QRectF(x + dx, y, 4, 5), 1, 1)
        painter.setPen(QPen(QColor('#85A9AB'), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(5, 73), QPointF(120, 73))


class HousingPages:
    """Miksin widoków akademików dla kandydata (wybór domu na mapie) oraz pracowników (zasięg i obsada)."""

    def page_housing(self):
        """Wybiera widok akademików odpowiedni do roli: formularz kandydata lub panel statystyk pracownika."""
        data = self.data['housing']
        if self.role == 'candidate':
            self.title('Akademiki', 'Osiedle Studenckie Politechniki Krakowskiej w Czyżynach')
            self.candidate_housing(data)
        else:
            self.housing_statistics(data)
        self.content.addStretch()

    def candidate_housing(self, data):
        """Renderuje widok wniosku o akademik z interaktywną mapą domów studenckich w Czyżynach."""
        campaign_id = self.data['campaign']['id']
        request = data['request']
        selected_code = request['allocated']['code'] if request and request['allocated'] else request['preferred'] if request else ''
        status, status_layout = card(17)
        status_row = box(horizontal=True, spacing=20)
        status_layout.addLayout(status_row)
        status_fields = box(spacing=9)
        status_row.addLayout(status_fields, 7)
        status_fields.addWidget(label('Twój wniosek', 19, NAVY, True))
        status_fields.addWidget(chip(request['label'] if request else 'Brak wniosku'))
        if request and request['allocated']:
            dorm = request['allocated']
            status_fields.addWidget(label(f"Gratulacje! Twój akademik to {dorm['code']} „{dorm['name']}”.", 15, TEAL, True, True))
            status_fields.addWidget(label('Skontaktuj się z administracją osiedla, aby sprawdzić termin, dokumenty do zakwaterowania i dane do wpłaty.', 13, MUTED, wrap=True))
        elif not data['published']:
            status_fields.addWidget(label(f"Składanie wniosków do {date(data['ends_at'])}. Wyniki pojawią się po zakończeniu wszystkich tur.",
                                          13, MUTED, wrap=True))
            if data['my_distance'] is None:
                status_fields.addWidget(button('Ustal położenie adresu w profilu', lambda: self.navigate('profile'), secondary=True))
            else:
                status_fields.addWidget(label(f"{km(data['my_distance'])} w linii prostej od adresu zamieszkania do kampusu Warszawska.",
                                              13, NAVY, True, True))
                if request and request['status'] == 'pending' and request['distance'] != data['my_distance']:
                    status_fields.addWidget(label(f"We wniosku zapisana jest odległość {km(request['distance'])}. Zapisz preferencję ponownie, aby użyć aktualnego adresu.",
                                                  13, '#805015', wrap=True))
            if data['block']:
                status_fields.addWidget(label(data['block'], 13, '#805015', wrap=True))
        elif not request:
            status_fields.addWidget(label('W tej edycji zakończono rozpatrywanie wniosków.', 13, MUTED, wrap=True))
        summary = QFrame()
        summary.setObjectName('housing-residence-summary')
        set_themed_style(
            summary,
            'QFrame#housing-residence-summary { border:1px solid #D7E8ED; border-radius:12px; '
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #EAF2FA,stop:1 #EDF7F3); }',
            f'QFrame#housing-residence-summary {{ border:1px solid {DARK_BORDER}; border-radius:12px; '
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #1C3049,stop:1 #1C3B3D); }',
        )
        summary_row = box(summary, horizontal=True, margins=12, spacing=8)
        summary_row.addWidget(ResidenceIllustration())
        summary_text = box(spacing=3)
        summary_text.addWidget(label('Osiedle w Czyżynach', 15, NAVY, True, True))
        summary_text.addWidget(label(f"{len(data['dorms'])} domy studenckie", 12, TEAL, True, True))
        seats = f"{data['capacity']:,}".replace(',', '\u202f')
        summary_text.addWidget(label(f'{seats} miejsc w tej edycji', 12, MUTED, wrap=True))
        summary_row.addLayout(summary_text, 1)
        status_row.addWidget(summary, 4)
        self.content.addWidget(status)

        tile_row = box(horizontal=True, spacing=16)
        left, options = card(16)
        options.addWidget(label('Wybierz preferowany dom', 19, NAVY, True, True))
        options.addWidget(label('Odległość decyduje o przyznaniu miejsca, a punkty rekrutacyjne o pierwszeństwie wyboru domu.', 12, MUTED, wrap=True))
        map_widget = CampusMap(data)
        choices = {}
        current = selected_code
        for dorm in data['dorms']:
            code = dorm['code']
            choice = button(f"{code} · {dorm['name']}   |   {dorm['address']}",
                            lambda _=False, value=code: select(value), secondary=True)
            choice.setCheckable(True)
            choices[code] = choice
            options.addWidget(choice)
        options.addStretch()
        selection = button('Zapisz preferencję' if request and request['status'] == 'pending' else 'Złóż wniosek o akademik',
                           lambda: self.mutate({'action': 'housing_apply', 'campaign_id': campaign_id, 'preferred': current}))
        if not data['published']:
            options.addWidget(selection)
        if not data['published'] and request and request['status'] == 'pending':
            def withdraw():
                if QMessageBox.question(self, 'Wniosek o akademik', 'Wycofać wniosek o miejsce?') == QMessageBox.StandardButton.Yes:
                    self.mutate({'action': 'housing_withdraw', 'campaign_id': campaign_id})
            options.addWidget(button('Wycofaj wniosek', withdraw, danger=True))
        tile_row.addWidget(left, 5)

        right, view = card(16)
        view.addWidget(label('Domy studenckie przy ul. Skarżyńskiego', 18, NAVY, True, True))
        view.addWidget(map_widget)
        view.addWidget(map_widget.attribution())
        details = label('', 13, MUTED, wrap=True)
        view.addWidget(details)
        ed_links = self.editorial_data()['links']
        links = box(horizontal=True, spacing=8)
        links.addWidget(website('Osiedle i mapa', ed_links['housing_map']), 1)
        links.addWidget(website('Cennik', ed_links['housing_fees']), 1)
        if request and request['allocated']:
            links.addWidget(website('Zakwaterowanie', ed_links['housing_url']), 1)
        view.addLayout(links)
        tile_row.addWidget(right, 6)
        self.content.addLayout(tile_row)

        def select(code):
            nonlocal current
            current = code
            map_widget.highlight(code)
            for key, control in choices.items():
                control.setChecked(key == code)
                control.setProperty('active', key == code)
                control.style().unpolish(control)
                control.style().polish(control)
            entry = next((d for d in data['dorms'] if d['code'] == code), None)
            details.setText(f"{entry['description']} Liczba miejsc w tej edycji: {entry['seats']}."
                            if entry else 'Wybierz punkt na mapie lub dom z listy, aby zobaczyć ofertę.')
            selection.setEnabled(bool(code) and not data['block'])

        map_widget.selected.connect(select)
        select(selected_code)

    def housing_statistics(self, data):
        """Pokazuje etap rozpatrywania wniosków, obsadę i działania dostępne administratorowi."""
        campaign = self.data['campaign']
        published = data['published']
        administrator = self.role == 'admin'
        latest = (self.data.get('campaigns') or [campaign])[0]
        is_latest = campaign['id'] == latest['id']
        now = datetime.fromisoformat(campaign['now'])
        if published:
            status = chip('Przydział opublikowany', '#0F6A58', '#E6F4F0')
        elif now < datetime.fromisoformat(campaign['start']):
            status = chip('Przed przyjmowaniem wniosków')
        elif now < datetime.fromisoformat(data['ends_at']):
            status = chip('Przyjmowanie wniosków', '#2563A7', '#EAF1FA')
        else:
            status = chip('Oczekuje na zamknięcie naboru', '#8A550B', '#FFF5E2')
        self.title('Akademiki', campaign['name'], trailing=status)

        counts = data['counts']
        metrics = box(horizontal=True, spacing=14)
        if published:
            measures = [
                ('Przydzielone miejsca', counts.get('awarded', 0), '#0F6A58'),
                ('Wnioski na rezerwie', counts.get('reserve', 0), '#8A550B'),
                ('Bez potwierdzonego przyjęcia', counts.get('ineligible', 0), MUTED),
            ]
        else:
            measures = [
                ('Wnioski oczekujące', counts.get('pending', 0), '#2563A7'),
                ('Wycofane wnioski', counts.get('withdrawn', 0), MUTED),
            ]
        for title, number, color in [('Bieżąca pula miejsc', data['capacity'], NAVY), *measures]:
            total, fields = card(15)
            fields.addWidget(label(f'{number:,}'.replace(',', '\u202f'), 30, color, True))
            fields.addWidget(label(title, 12, MUTED, True, True))
            metrics.addWidget(total, 1)
        self.content.addLayout(metrics)

        row = box(horizontal=True, spacing=16)
        panel, body = card(18)
        body.addWidget(label('Przydział miejsc', 19, NAVY, True, True))
        if not published:
            body.addWidget(label(
                f"Termin wniosków: {date(data['ends_at'])}. Miejsca są przydzielane przy zamknięciu naboru po zakończeniu wszystkich tur.",
                13, MUTED, wrap=True,
            ))
            if administrator:
                def open_admission_stage():
                    self.filters['admin_tab'] = 'Nabór i symulacja'
                    self.navigate('admin')

                body.addWidget(button('Przejdź do etapu naboru →', open_admission_stage, secondary=True),
                               0, Qt.AlignmentFlag.AlignLeft)
        coverage = CampusMap(data, overview=True)
        body.addWidget(coverage)
        body.addWidget(coverage.attribution())
        if published:
            distance = data['min_distance']
            text = 'W tej edycji nie przyznano miejsc.' if distance is None else (
                f'Najmniejsza odległość wśród zakwaterowanych od kampusu Warszawska: {km(distance)}.'
            )
            if distance is not None and not data['cutoff_used']:
                text += ' Miejsca wystarczyły dla wszystkich uprawnionych wniosków.'
            body.addWidget(label(text, 13, MUTED, wrap=True))
        body.addStretch()

        homes, fields = card(18)
        fields.addWidget(label('Domy studenckie w Czyżynach', 19, NAVY, True, True))
        if published and not is_latest:
            fields.addWidget(label('Przydziały pochodzą z wybranej edycji. Liczba miejsc odpowiada bieżącym limitom domów.',
                                   12, MUTED, wrap=True))
        if administrator:
            from .cms_dialogs import open_dorm_edit_dialog
            if not campaign['closed']:
                fields.addWidget(label('Wybierz dom, aby edytować jego dane lub limit miejsc.', 12, MUTED, wrap=True))
            else:
                fields.addWidget(label('Dane domów można uaktualniać także po przydziale. Limity miejsc tej edycji są zablokowane.',
                                       12, MUTED, wrap=True))
        for dorm in data['dorms']:
            code, seats = dorm['code'], dorm['seats']
            used = data['per_dorm'].get(code, 0)
            item_box = QFrame()
            item_box.setObjectName('dormRow')
            ib = box(item_box, margins=11, spacing=5)
            top = box(horizontal=True, spacing=8)
            identity = box(spacing=3)
            identity.addWidget(label(f"{code} · {dorm['name']}", 14, NAVY, True, True))
            identity.addWidget(label(dorm['address'], 11, MUTED, wrap=True))
            top.addLayout(identity, 1)
            if administrator:
                edit_btn = button('Edytuj dom', lambda _=False, dm=dorm: open_dorm_edit_dialog(self, dm), secondary=True)
                edit_btn.setAccessibleName(f'Edytuj dom studencki {code}')
                top.addWidget(edit_btn, 0, Qt.AlignmentFlag.AlignTop)
            ib.addLayout(top)
            numbers = f'Limit miejsc: {seats}'
            if published:
                numbers += f' · Przydzielono: {used}'
            ib.addWidget(label(numbers, 12, '#0F6A58' if used else NAVY, True, True))
            ib.addWidget(label(dorm['description'], 11, MUTED, wrap=True))
            if published and is_latest:
                bar = QProgressBar()
                bar.setRange(0, seats)
                bar.setValue(min(used, seats))
                bar.setTextVisible(False)
                bar.setFixedHeight(6)
                bar.setAccessibleName(f'Obsada domu studenckiego {code}')
                set_themed_style(bar,
                                 'QProgressBar { border:none; border-radius:3px; background:#E4ECF6; } QProgressBar::chunk { border-radius:3px; background:#0F6A58; }',
                                 f'QProgressBar {{ border:none; border-radius:3px; background:{DARK_PANEL}; }} QProgressBar::chunk {{ border-radius:3px; background:#48B9A4; }}')
                ib.addWidget(bar)
            fields.addWidget(item_box)
        fields.addStretch()
        ed_links = self.editorial_data()['links']
        links = box(horizontal=True, spacing=8)
        links.addWidget(website('Osiedle i mapa', ed_links['housing_map']), 1)
        links.addWidget(website('Cennik', ed_links['housing_fees']), 1)
        fields.addLayout(links)
        row.addWidget(homes, 6)
        row.addWidget(panel, 5)
        self.content.addLayout(row)
