"""Zakładka akademików: składanie wniosków z mapą osiedla w Czyżynach oraz statystyki przydziału."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QMessageBox, QProgressBar, QWidget

from admissions.campus import HOUSING_FEES, HOUSING_MAP, HOUSING_URL
from .campus_map import CampusMap
from .discover import website
from .pages import date
from .theme import DARK_BORDER, DARK_PANEL, set_themed_style
from .widgets import MUTED, NAVY, box, button, card, chip, label

TEAL = '#147D69'


def km(value):
    return f'{float(value):.2f}'.replace('.', ',') + ' km'


class ResidenceIllustration(QWidget):
    """Prosta ilustracja wektorowa budynków osiedla studenckiego rysowana przez QPainter."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(126, 84)

    def paintEvent(self, event):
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
        data = self.data['housing']
        trailing = None
        if self.role != 'candidate':
            trailing = box(horizontal=True, spacing=10)
            trailing.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            trailing.addWidget(chip(
                'Przydział opublikowany' if data['published'] else 'Zbieranie wniosków',
                '#0F6A58' if data['published'] else '#2563A7',
                '#E6F4F0' if data['published'] else '#EAF1FA',
            ))
            trailing.addWidget(label(f"Termin: {date(data['ends_at'])}", 12, MUTED))
        self.title('Akademiki', 'Osiedle Studenckie Politechniki Krakowskiej w Czyżynach', trailing=trailing)
        if self.role == 'candidate':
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
        """Renderuje statystyki zakwaterowania, mapę promienia przydziału i obsadę akademików (z edycją CMS dla admina)."""
        counts = data['counts']
        metrics = box(horizontal=True, spacing=14)
        for title, number, color in [
            ('Miejsca w edycji', data['capacity'], NAVY),
            ('Wnioski oczekujące', counts.get('pending', 0), '#2563A7'),
            ('Zakwaterowanie przyznane', counts.get('awarded', 0), '#0F6A58'),
            ('Wnioski na rezerwie', counts.get('reserve', 0), '#8A550B'),
        ]:
            total, fields = card(15)
            fields.addWidget(label(f'{number:,}'.replace(',', '\u202f'), 30, color, True))
            fields.addWidget(label(title, 12, MUTED, True, True))
            metrics.addWidget(total, 1)
        self.content.addLayout(metrics)

        row = box(horizontal=True, spacing=16)
        panel, body = card(18)
        body.addWidget(label('Zasięg przydziału od kampusu Warszawska', 19, NAVY, True, True))
        coverage = CampusMap(data, overview=True)
        body.addWidget(coverage)
        body.addWidget(coverage.attribution())
        distance = data['min_distance']
        text = f'Najmniejsza odległość wśród przyjętych: {km(distance)}.' if distance is not None else (
            'W tej edycji nie przyznano miejsc.' if data['published'] else 'Okrąg promienia pojawi się po rozpatrzeniu wniosków na koniec naboru.')
        if distance is not None and not data['cutoff_used']:
            text += ' Miejsca wystarczyły dla wszystkich uprawnionych wniosków.'
        body.addWidget(label(text, 13, MUTED, wrap=True))
        row.addWidget(panel, 6)

        homes, fields = card(18)
        fields.addWidget(label('Obsada domów studenckich', 19, NAVY, True))
        fields.addWidget(label('Podział puli miejsc pomiędzy cztery domy studenckie w Czyżynach.', 12, MUTED, wrap=True))
        for dorm in data['dorms']:
            used = data['per_dorm'].get(dorm['code'], 0)
            seats = max(1, int(dorm['seats']))
            item_box = QFrame()
            item_box.setObjectName('dormRow')
            ib = box(item_box, margins=11, spacing=5)
            top = box(horizontal=True, spacing=8)
            top.addWidget(label(f"{dorm['code']} · {dorm['name']}", 14, NAVY, True), 1)
            top.addWidget(label(f"{used} / {dorm['seats']}", 13, '#0F6A58' if used else NAVY, True))
            if self.role == 'admin':
                from .cms_dialogs import open_dorm_edit_dialog
                edit_btn = button('Edytuj', lambda _=False, dm=dorm: open_dorm_edit_dialog(self, dm), secondary=True)
                edit_btn.setStyleSheet('QPushButton { border-radius:7px; padding:3px 10px; font-size:11px; font-weight:600; }')
                top.addWidget(edit_btn)
            ib.addLayout(top)
            ib.addWidget(label(f"{dorm['address']} — {dorm['description']}", 11, MUTED, wrap=True))
            bar = QProgressBar()
            bar.setRange(0, seats)
            bar.setValue(min(used, seats))
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            set_themed_style(bar,
                             'QProgressBar { border:none; border-radius:3px; background:#E4ECF6; } QProgressBar::chunk { border-radius:3px; background:#0F6A58; }',
                             f'QProgressBar {{ border:none; border-radius:3px; background:{DARK_PANEL}; }} QProgressBar::chunk {{ border-radius:3px; background:#48B9A4; }}')
            ib.addWidget(bar)
            fields.addWidget(item_box)
        fields.addStretch()
        ed_links = self.editorial_data()['links']
        links = box(horizontal=True, spacing=8)
        links.addWidget(website('Osiedle Studenckie PK', ed_links['housing_map']), 1)
        links.addWidget(website('Cennik', ed_links['housing_fees']), 1)
        fields.addLayout(links)
        row.addWidget(homes, 5)
        self.content.addLayout(row)
