"""Kontekstowe okna dialogowe CMS i kontrolki edycji treści w panelu administratora.

Plik dostarcza gotowe formularze okienkowe, dzięki którym administrator może bez edycji kodu
zmieniać opisy i czesne kierunków, sylwetki wykładowców, dane akademików, harmonogram tur (F04),
banery, linki oraz zdjęcia na stronach portalu. Zmiany wysyłane są do API serwera i od razu
widoczne zarówno w aplikacji desktopowej, jak i w portalu webowym dla kandydatów.
"""
from copy import deepcopy
from datetime import datetime
from html import escape
import re

from PySide6.QtCore import QDateTime, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIntValidator, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QDateTimeEdit, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QTextEdit, QVBoxLayout, QWidget,
)

from .client import asynchronously
from .media import builtin_asset_items, load_editorial_pixmap, seed_pixmap_cache
from .pages import dialog
from .photos import draw_cover
from .theme import DARK_MUTED, DARK_PANEL, set_themed_style, theme_value
from .visuals import tint
from .widgets import BORDER, MUTED, NAVY, box, button, card, chip, combo, label, line_icon

DEGREE_LABELS = {'I': 'I stopień', 'II': 'II stopień', 'PG': 'Podyplomowe'}


def _set_line(widget, text):
    widget.setText(str(text or ''))
    widget.setCursorPosition(0)


def _int_field(value, lo, hi, width=104):
    edit = QLineEdit(str(value))
    edit.setValidator(QIntValidator(lo, hi, edit))
    edit.setFixedWidth(width)
    return edit


def _open_https(url):
    text = str(url or '').strip()
    if text.startswith('https://'):
        QDesktopServices.openUrl(QUrl(text))


class UrlFieldRow(QWidget):
    """Pole adresu HTTPS z ustawieniem kursora na początku i przyciskiem natychmiastowego podglądu linku."""

    def __init__(self, initial='', placeholder='https://…', parent=None):
        super().__init__(parent)
        lay = box(self, horizontal=True, margins=0, spacing=6)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        _set_line(self.edit, initial)
        lay.addWidget(self.edit, 1)
        self.open_btn = button('', lambda: _open_https(self.edit.text()), secondary=True)
        self.open_btn.setIcon(line_icon('external', NAVY))
        self.open_btn.setProperty('compact', True)
        self.open_btn.setFixedWidth(36)
        self.open_btn.setToolTip('Otwórz adres w przeglądarce, aby zweryfikować link')
        self.open_btn.setAccessibleName('Otwórz link w przeglądarce')
        lay.addWidget(self.open_btn)
        self.edit.textChanged.connect(self._sync_btn)
        self._sync_btn()

    def _sync_btn(self):
        self.open_btn.setEnabled(self.edit.text().strip().startswith('https://'))

    def text(self):
        """Zwraca wpisany adres URL pozbawiony zbędnych spacji na końcach."""
        return self.edit.text().strip()

    def setText(self, val):
        """Ustawia nowy tekst w polu adresu i przewija kursor na jego początek."""
        _set_line(self.edit, val)


class ImagePreviewBox(QWidget):
    """Podgląd grafiki w zaokrąglonym prostokącie lub okręgu (obsługuje własne zdjęcia i wektorowe awatary)."""

    def __init__(self, width=240, height=130, *, circular=False, accent=NAVY, parent=None):
        super().__init__(parent)
        self.circular = circular
        self.accent = accent
        self.pixmap = None
        self.avatar_variant = None
        if width is None:
            self.setFixedHeight(height)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setFixedSize(width, height)

    def set_pixmap(self, pixmap):
        """Ustawia podgląd konkretnego zdjęcia i wyłącza tryb rysowania awatara wektorowego."""
        self.pixmap = pixmap
        self.avatar_variant = None
        self.update()

    def set_avatar(self, variant, accent=None):
        """Przełącza podgląd na wybrany wariant ilustracyjnego awatara w kolorze wydziału."""
        self.pixmap = None
        self.avatar_variant = int(variant) % 18
        if accent:
            self.accent = accent
        self.update()

    def paintEvent(self, event):
        """Rysuje zaokrągloną lub okrągłą ramkę podglądu wraz ze zdjęciem, awatarem albo komunikatem zastępczym."""
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        clip = QPainterPath()
        if self.circular:
            clip.addEllipse(area)
        else:
            clip.addRoundedRect(area, 10, 10)
        p.setClipPath(clip)
        p.fillRect(area, QColor(theme_value('#EAF1F8', DARK_PANEL)))
        if self.pixmap is not None and not self.pixmap.isNull():
            draw_cover(p, area, self.pixmap)
        elif self.avatar_variant is not None:
            from .lecturers import avatar as draw_avatar
            draw_avatar(p, area, self.avatar_variant, self.accent)
        else:
            p.setPen(QColor(theme_value(MUTED, DARK_MUTED)))
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, 'Brak podglądu')
        p.setClipping(False)
        p.setPen(QPen(QColor(self.accent if self.circular else BORDER), 2 if self.circular else 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.circular:
            p.drawEllipse(area)
        else:
            p.drawRoundedRect(area, 10, 10)
        p.end()


class AssetLibraryDialog(QDialog):
    """Galeria miniatur umożliwiająca wybór wbudowanych grafik Politechniki Krakowskiej i Krakowa."""

    def __init__(self, parent, current=''):
        super().__init__(parent)
        self.setWindowTitle('Biblioteka grafik PK i Krakowa')
        self.resize(780, 560)
        self.selected_path = None
        self.selected_credit = ''
        root = box(self, margins=18, spacing=12)
        root.addWidget(label('Wybierz grafikę z biblioteki PK', 20, NAVY, True))
        root.addWidget(label('Kliknij miniaturę, aby użyć wbudowanego zdjęcia uczelni, wydziału lub Krakowa.', 12, MUTED, wrap=True))

        filter_row = box(horizontal=True, spacing=8)
        self.group_buttons = {}
        self.active_group = 'Wszystkie'
        for grp in ('Wszystkie', 'PK', 'Kraków', 'Wydziały'):
            btn = button(grp, lambda _=False, g=grp: self._set_group(g), secondary=True)
            btn.setCheckable(True)
            self.group_buttons[grp] = btn
            filter_row.addWidget(btn)
        filter_row.addStretch()
        root.addLayout(filter_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet('QScrollArea { border:none; background:transparent; }')
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 2, 8, 2)
        self.grid.setSpacing(12)
        scroll.setWidget(self.grid_host)
        root.addWidget(scroll, 1)

        footer = box(horizontal=True)
        footer.addStretch()
        footer.addWidget(button('Anuluj', self.reject, secondary=True))
        root.addLayout(footer)

        self.items = builtin_asset_items()
        self.current = current
        self._set_group('Wszystkie')

    def _set_group(self, grp):
        self.active_group = grp
        for name, btn in self.group_buttons.items():
            active = name == grp
            btn.setChecked(active)
            btn.setProperty('secondary', not active)
            btn.setStyleSheet('QPushButton { padding:6px 14px; }')
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        visible = [it for it in self.items if grp == 'Wszystkie' or it['group'] == grp]
        for idx, item in enumerate(visible):
            tile = QFrame()
            is_cur = item['path'] == self.current
            tile.setObjectName('assetTile')
            tile.setProperty('activeAsset', is_cur)
            tl = box(tile, margins=9, spacing=6)
            preview = ImagePreviewBox(None, 112)
            preview.set_pixmap(load_editorial_pixmap(None, item['path']))
            tl.addWidget(preview)
            tl.addWidget(label(item['label'], 12, NAVY, True, True))
            if item.get('credit'):
                tl.addWidget(label(item['credit'], 10, MUTED, wrap=True))
            tl.addStretch()
            pick = button('Aktywna grafika' if is_cur else 'Wybierz tę grafikę',
                          lambda _=False, it=item: self._choose(it), secondary=not is_cur)
            tl.addWidget(pick)
            self.grid.addWidget(tile, idx // 3, idx % 3)

    def _choose(self, item):
        self.selected_path = item['path']
        self.selected_credit = item.get('credit', '')
        self.accept()


class ImagePickerWidget(QWidget):
    """Kontrolka wyboru grafiki: podgląd na żywo, przesyłanie (JPG/PNG/WebP), biblioteka PK i reset."""

    changed = Signal(str)

    def __init__(self, host, *, kind='photo', current='', default_ref='',
                 allow_library=True, circular=False, accent=NAVY, reset_label='Przywróć domyślne', parent=None):
        super().__init__(parent)
        self.host = host
        self.kind = kind
        self.default_ref = default_ref
        self.current_ref = str(current or '')
        self.last_credit = ''
        self._tasks = []

        lay = box(self, horizontal=True, margins=0, spacing=14)
        self.preview = ImagePreviewBox(96 if circular else 236, 96 if circular else 128,
                                       circular=circular, accent=accent)
        lay.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignTop)

        right = box(spacing=8)
        self.status_lbl = label('', 11, MUTED, wrap=True)
        btn_row = box(horizontal=True, spacing=8)
        self.upload_btn = button('Wgraj zdjęcie…', self._upload_file)
        btn_row.addWidget(self.upload_btn)
        if allow_library:
            self.lib_btn = button('Biblioteka PK…', self._open_library, secondary=True)
            btn_row.addWidget(self.lib_btn)
        else:
            self.lib_btn = None
        self.reset_btn = button(reset_label, self._reset, secondary=True)
        btn_row.addWidget(self.reset_btn)
        btn_row.addStretch()
        right.addLayout(btn_row)
        right.addWidget(label('Format: JPG, PNG lub WebP (maks. 5 MB). Obraz zostanie bezpiecznie przeskalowany i zoptymalizowany.', 11, MUTED, wrap=True))
        right.addWidget(self.status_lbl)
        right.addStretch()
        lay.addLayout(right, 1)
        self._refresh_preview()

    def value(self):
        """Zwraca bieżącą ścieżkę wybranej grafiki (np. media/<hash>.jpg lub zasób wbudowany)."""
        return self.current_ref

    def set_value(self, ref):
        """Aktualizuje wybraną grafikę, odświeża podgląd i powiadamia formularz sygnałem changed."""
        self.current_ref = str(ref or '')
        self._refresh_preview()
        self.changed.emit(self.current_ref)

    def _refresh_preview(self):
        effective = self.current_ref or self.default_ref
        pm = load_editorial_pixmap(self.host.client, effective, self.default_ref)
        self.preview.set_pixmap(pm if not pm.isNull() else None)
        if not self.current_ref:
            self.status_lbl.setText('Aktywna grafika domyślna.' if self.default_ref else 'Brak własnego zdjęcia.')
        elif self.current_ref.startswith('media/'):
            self.status_lbl.setText('Wgrane własne zdjęcie (gotowe do zapisu).')
        else:
            self.status_lbl.setText(f'Grafika z biblioteki PK: {self.current_ref}')

    def _upload_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Wybierz zdjęcie', '', 'Obrazy (*.jpg *.jpeg *.png *.webp)'
        )
        if not path:
            return
        self.upload_btn.setEnabled(False)
        self.status_lbl.setText('Przesyłanie i optymalizacja zdjęcia…')

        def work():
            return self.host.client.request('/editorial/media', data={'kind': self.kind}, file=path)

        def done(res):
            self.upload_btn.setEnabled(True)
            ref = res['image']
            seed_pixmap_cache(self.host.client, ref, path)
            self.last_credit = ''
            self.set_value(ref)

        def fail(err):
            self.upload_btn.setEnabled(True)
            self.status_lbl.setText('Błąd przesyłania zdjęcia.')
            QMessageBox.warning(self, 'Nie udało się wgrać grafiki', err)

        self._tasks.append(asynchronously(work, done, fail))

    def _open_library(self):
        dlg = AssetLibraryDialog(self, current=self.current_ref or self.default_ref)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_path:
            self.last_credit = dlg.selected_credit
            self.set_value(dlg.selected_path)

    def _reset(self):
        self.last_credit = ''
        self.set_value('' if not self.default_ref else ('' if self.kind == 'avatar' else self.default_ref))


class _AvatarTile(QPushButton):
    """Pojedynczy klikalny kafelek wyboru wariantu ilustracji awatara w galerii."""

    def __init__(self, variant, accent, parent=None):
        super().__init__(parent)
        self.variant = variant
        self.accent = accent
        self.setCheckable(True)
        self.setFixedSize(50, 50)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f'Styl awatara {variant + 1}')

    def paintEvent(self, event):
        """Rysuje okrągły awatar i zaznacza obramowaniem aktywnie wybrany wariant."""
        from .lecturers import avatar as draw_avatar
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        draw_avatar(p, area, self.variant, self.accent)
        if self.isChecked():
            p.setPen(QPen(QColor(self.accent), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(self.rect()).adjusted(2, 2, -2, -2))
        p.end()


class AvatarGalleryWidget(QWidget):
    """Klikalna galeria 12 wariantów ilustracji wektorowych awatara wykładowcy."""

    selected = Signal(int)

    def __init__(self, accent=NAVY, current=0, parent=None):
        super().__init__(parent)
        self.accent = accent
        self.current = int(current) % 12
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.group = QButtonGroup(self)
        self.tiles = []
        for idx in range(12):
            tile = _AvatarTile(idx, accent)
            tile.setChecked(idx == self.current)
            tile.clicked.connect(lambda _=False, v=idx: self._pick(v))
            self.group.addButton(tile)
            self.tiles.append(tile)
            grid.addWidget(tile, idx // 6, idx % 6)

    def _pick(self, variant):
        self.current = variant
        self.selected.emit(variant)

    def set_accent(self, accent):
        """Zmienia kolor akcentu wszystkich awatarów w galerii po przełączeniu wydziału."""
        self.accent = accent
        for tile in self.tiles:
            tile.accent = accent
            tile.update()

    def value(self):
        """Zwraca numer aktualnie wybranego stylu awatara (0–11)."""
        return self.current


class TagChipsWidget(QWidget):
    """Interaktywna kontrolka tagów tematów badawczych (1–3 etykiety) zamiast tekstu rozdzielanego przecinkami."""

    def __init__(self, initial=None, max_items=3, parent=None):
        super().__init__(parent)
        self.max_items = max_items
        self.tags = [str(t).strip() for t in (initial or []) if str(t).strip()][:max_items]
        root = box(self, margins=0, spacing=6)
        self.chips_host = QWidget()
        self.chips_row = box(self.chips_host, horizontal=True, margins=0, spacing=6)
        root.addWidget(self.chips_host)
        add_row = box(horizontal=True, spacing=6)
        self.input = QLineEdit()
        self.input.setPlaceholderText('Wpisz temat badań i naciśnij Enter…')
        self.input.setMaxLength(40)
        self.input.returnPressed.connect(self._add)
        add_row.addWidget(self.input, 1)
        self.add_btn = button('+ Dodaj temat', self._add, secondary=True)
        add_row.addWidget(self.add_btn)
        self.counter = label('', 11, MUTED)
        add_row.addWidget(self.counter)
        root.addLayout(add_row)
        self._render()

    def _render(self):
        while self.chips_row.count():
            item = self.chips_row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for idx, tag in enumerate(self.tags):
            pill = QFrame()
            pill.setObjectName('tagPill')
            pl = box(pill, horizontal=True, margins=0, spacing=5)
            pl.setContentsMargins(11, 4, 6, 4)
            pl.addWidget(label(tag, 12, NAVY, True))
            rem = QPushButton('×')
            rem.setFixedSize(20, 20)
            rem.setCursor(Qt.CursorShape.PointingHandCursor)
            geometry = 'background:transparent; border:none; font-weight:700; padding:0; min-height:18px;'
            set_themed_style(rem, f'QPushButton {{ {geometry} color:#53667E; }} QPushButton:hover {{ color:#B23C47; }}',
                             f'QPushButton {{ {geometry} color:{DARK_MUTED}; }} QPushButton:hover {{ color:#FFBBC3; }}')
            rem.setAccessibleName(f'Usuń temat {tag}')
            rem.clicked.connect(lambda _=False, i=idx: self._remove(i))
            pl.addWidget(rem)
            self.chips_row.addWidget(pill)
        self.chips_row.addStretch()
        can_add = len(self.tags) < self.max_items
        self.input.setEnabled(can_add)
        self.add_btn.setEnabled(can_add)
        self.counter.setText(f'{len(self.tags)} / {self.max_items}')

    def _add(self):
        text = ' '.join(self.input.text().split())
        if not text or len(self.tags) >= self.max_items:
            return
        if text.casefold() in {t.casefold() for t in self.tags}:
            self.input.clear()
            return
        self.tags.append(text[:40])
        self.input.clear()
        self._render()

    def _remove(self, idx):
        if 0 <= idx < len(self.tags):
            self.tags.pop(idx)
            self._render()

    def values(self):
        """Zwraca ostateczną listę tagów, dołączając ewentualny wpis z pola tekstowego przed zatwierdzeniem."""
        pending = ' '.join(self.input.text().split())
        out = list(self.tags)
        if pending and len(out) < self.max_items and pending.casefold() not in {t.casefold() for t in out}:
            out.append(pending[:40])
        return out


# Kontekstowe okna dialogowe CMS

def open_program_edit_dialog(host, program_id):
    """Otwiera edytor kierunku studiów: zdjęcie nagłówkowe, opis, sekcja „O kierunku” i czesne studiów płatnych."""
    programs = host.data.get('programs') or []
    prog = next((p for p in programs if p['id'] == program_id), None)
    if not prog:
        QMessageBox.information(host, 'Edycja kierunku', 'Odśwież widok, aby wczytać dane kierunku.')
        return
    fac_color = next((f['color'] for f in host.editorial_data()['lecturers']['faculties'] if f['code'] == prog['faculty']), NAVY)
    d = dialog(host, f"Edycja kierunku · {prog['name']}",
               f"{prog['faculty']} · {prog['faculty_name']} — opis, grafika nagłówkowa i czesne studiów płatnych",
               860, accent=fac_color)
    story = prog.get('story') or {}
    default_img = prog.get('default_image') or 'kampus-pk.jpg'
    custom_img = str(story.get('image') or '')

    d.form.addWidget(label('Zdjęcie nagłówkowe kierunku (widoczne w szczegółach oferty)', 12, NAVY, True))
    img_picker = ImagePickerWidget(
        host, kind='banner', current=custom_img, default_ref=default_img,
        reset_label='Domyślne wydziału',
    )
    d.form.addWidget(img_picker)

    d.form.addWidget(label('Krótki opis kierunku (katalog)', 12, NAVY, True))
    desc = QTextEdit()
    desc.setFixedHeight(68)
    desc.setPlainText(prog.get('description', ''))
    d.form.addWidget(desc)

    d.form.addWidget(label('Link źródłowy kierunku na stronie PK (opcjonalnie, https://)', 12, NAVY, True))
    source_row = UrlFieldRow(prog.get('source', ''), 'https://rekrutacja.pk.edu.pl/…')
    d.form.addWidget(source_row)

    d.form.addWidget(label('Wprowadzenie („O kierunku”)', 12, NAVY, True))
    lead = QTextEdit()
    lead.setFixedHeight(64)
    lead.setPlainText(story.get('lead', ''))
    d.form.addWidget(lead)

    grid = QGridLayout()
    grid.setSpacing(10)
    grid.addWidget(label('Przykładowy projekt / zadanie', 12, NAVY, True), 0, 0)
    grid.addWidget(label('Gdzie po studiach (kariera)', 12, NAVY, True), 0, 1)
    project = QTextEdit()
    project.setFixedHeight(64)
    project.setPlainText(story.get('project', ''))
    career = QTextEdit()
    career.setFixedHeight(64)
    career.setPlainText(story.get('career', ''))
    grid.addWidget(project, 1, 0)
    grid.addWidget(career, 1, 1)
    d.form.addLayout(grid)

    paid = prog.get('paid_offers') or []
    campaign_closed = bool(host.data.get('campaign', {}).get('closed'))
    tuition_inputs = {}
    if paid:
        t_box = QFrame()
        t_box.setObjectName('tuitionPanel')
        tl = box(t_box, margins=12, spacing=8)
        tl.addWidget(label('Czesne semestralne — studia płatne w bieżącej edycji', 13, NAVY, True))
        if campaign_closed:
            tl.addWidget(label('Edycja jest zamknięta — nie można modyfikować czesnego.', 11, '#8A550B', wrap=True))
        for off in paid:
            row = box(horizontal=True, spacing=8)
            row.addWidget(label(f"{off['degree_label']} · {off['mode_label']}", 12, NAVY, True), 1)
            inp = QLineEdit(off.get('tuition_per_semester', ''))
            inp.setFixedWidth(120)
            inp.setPlaceholderText('np. 4200.00')
            inp.setEnabled(not campaign_closed)
            row.addWidget(inp)
            row.addWidget(label('zł / semestr', 12, MUTED))
            tl.addLayout(row)
            tuition_inputs[str(off['id'])] = inp
        d.form.addWidget(t_box)
    else:
        d.form.addWidget(label('Ten kierunek w bieżącej edycji obejmuje wyłącznie bezpłatne studia stacjonarne.', 11, MUTED, wrap=True))

    def save():
        # Jeśli wybrano z powrotem domyślną grafikę wydziału, zapisujemy pustą wartość zamiast nadpisania.
        chosen_img = img_picker.value()
        if chosen_img == default_img and not custom_img:
            chosen_img = ''
        elif chosen_img == default_img:
            chosen_img = ''
        payload = {
            'action': 'admin_update_program',
            'program_id': prog['id'],
            'description': desc.toPlainText().strip(),
            'source': source_row.text(),
            'image': chosen_img,
            'story': {
                'lead': lead.toPlainText().strip(),
                'project': project.toPlainText().strip(),
                'career': career.toPlainText().strip(),
                'image': chosen_img,
            },
        }
        if tuition_inputs and not campaign_closed:
            payload['offer_tuitions'] = {oid: inp.text().strip() for oid, inp in tuition_inputs.items() if inp.text().strip()}
        host.mutate(payload, d)

    d.buttons.addWidget(button('Zapisz zmiany kierunku', save))
    d.resize(860, 760)
    d.exec()


def open_lecturer_edit_dialog(host, person=None, default_faculty='WIiM'):
    """Otwiera wizualny edytor sylwetki wykładowcy z wyborem zdjęcia portretowego lub galerii awatarów."""
    lect = deepcopy(host.editorial_data()['lecturers'])
    faculties = lect['faculties']
    fac_colors = {f['code']: f['color'] for f in faculties}
    is_new = person is None
    cur = deepcopy(person) if person else {
        'id': '', 'faculty': default_faculty, 'name': '', 'focus': '', 'course': '',
        'program': '', 'semester': 3, 'bio': '', 'exercise': '', 'themes': [],
        'works': [{'kind': 'Publikacja', 'title': '', 'illustrative': True}],
        'quote': '', 'avatar': len(lect['people']) % 12, 'photo': '',
    }
    accent = fac_colors.get(cur['faculty'], NAVY)
    d = dialog(host, 'Nowa sylwetka wykładowcy' if is_new else f"Edycja · {cur['name']}",
               'Wgraj własne zdjęcie portretowe albo wybierz styl ilustracji awatara i uzupełnij kartę prowadzącego.',
               840, accent=accent)

    # Sekcja wizerunku: przełącznik na żywo między zdjęciem portretowym a awatarem ilustracyjnym
    port_card, port_lay = card(14)
    port_lay.setSpacing(10)
    mode_row = box(horizontal=True, spacing=8)
    mode_row.addWidget(label('Wizerunek prowadzącego:', 13, NAVY, True))
    use_photo = bool(cur.get('photo'))
    btn_avatar = button('Awatar ilustracyjny', secondary=True)
    btn_photo = button('Zdjęcie portretowe', secondary=True)
    mode_row.addWidget(btn_avatar)
    mode_row.addWidget(btn_photo)
    mode_row.addStretch()
    port_lay.addLayout(mode_row)

    avatar_box = QWidget()
    av_lay = box(avatar_box, horizontal=True, margins=0, spacing=14)
    av_preview = ImagePreviewBox(96, 96, circular=True, accent=accent)
    av_preview.set_avatar(cur.get('avatar', 0), accent)
    av_lay.addWidget(av_preview, 0, Qt.AlignmentFlag.AlignVCenter)
    av_gallery = AvatarGalleryWidget(accent=accent, current=cur.get('avatar', 0))
    av_gallery.selected.connect(lambda v: av_preview.set_avatar(v, fac_colors.get(fac_combo.currentData(), NAVY)))
    av_lay.addWidget(av_gallery, 1)
    port_lay.addWidget(avatar_box)

    photo_picker = ImagePickerWidget(
        host, kind='avatar', current=cur.get('photo', ''), allow_library=False,
        circular=True, accent=accent, reset_label='Usuń zdjęcie',
    )
    port_lay.addWidget(photo_picker)
    d.form.addWidget(port_card)

    state = {'mode': 'photo' if use_photo else 'avatar'}

    def set_portrait_mode(mode):
        state['mode'] = mode
        avatar_box.setVisible(mode == 'avatar')
        photo_picker.setVisible(mode == 'photo')
        for b, m in ((btn_avatar, 'avatar'), (btn_photo, 'photo')):
            b.setProperty('secondary', m != mode)
            b.setStyleSheet('QPushButton { padding:6px 13px; }')

    btn_avatar.clicked.connect(lambda: set_portrait_mode('avatar'))
    btn_photo.clicked.connect(lambda: set_portrait_mode('photo'))

    # Główny formularz dwukolumnowy
    grid = QGridLayout()
    grid.setSpacing(10)
    fac_combo = combo([(f"{f['code']} · {f['name']}", f['code']) for f in faculties], 'Wydział')
    fac_combo.setCurrentIndex(max(0, fac_combo.findData(cur['faculty'])))
    sem_inp = _int_field(cur.get('semester', 3), 1, 10, width=110)

    def on_fac_change():
        c = fac_colors.get(fac_combo.currentData(), NAVY)
        av_gallery.set_accent(c)
        av_preview.set_avatar(av_gallery.value(), c)
        photo_picker.preview.accent = c
        photo_picker.preview.update()

    fac_combo.currentIndexChanged.connect(on_fac_change)

    name_inp = QLineEdit(); _set_line(name_inp, cur.get('name', ''))
    name_inp.setPlaceholderText('np. dr inż. Jan Kowalski')
    focus_inp = QLineEdit(); _set_line(focus_inp, cur.get('focus', ''))
    focus_inp.setPlaceholderText('Krótkie hasło przewodnie, np. Roboty w praktyce')
    course_inp = QLineEdit(); _set_line(course_inp, cur.get('course', ''))
    course_inp.setPlaceholderText('Nazwa prowadzonego przedmiotu')
    prog_inp = QLineEdit(); _set_line(prog_inp, cur.get('program', ''))
    prog_inp.setPlaceholderText('Nazwa kierunku studiów')
    w0 = (cur.get('works') or [{}])[0]
    wkind_inp = QLineEdit(); _set_line(wkind_inp, w0.get('kind', 'Publikacja'))
    wtitle_inp = QLineEdit(); _set_line(wtitle_inp, w0.get('title', ''))
    quote_inp = QLineEdit(); _set_line(quote_inp, cur.get('quote', ''))
    quote_inp.setPlaceholderText('Krótka zachęta / cytat dla kandydata')

    def add_field(r, c, lbl, w):
        cell = box(spacing=3)
        cell.addWidget(label(lbl, 11, MUTED, True))
        cell.addWidget(w)
        grid.addLayout(cell, r, c)

    add_field(0, 0, 'Wydział', fac_combo)
    add_field(0, 1, 'Semestr (1–10)', sem_inp)
    add_field(1, 0, 'Imię i nazwisko', name_inp)
    add_field(1, 1, 'Hasło przewodnie', focus_inp)
    add_field(2, 0, 'Przedmiot', course_inp)
    add_field(2, 1, 'Kierunek', prog_inp)
    add_field(3, 0, 'Rodzaj dorobku', wkind_inp)
    add_field(3, 1, 'Tytuł przykładowego dorobku', wtitle_inp)
    d.form.addLayout(grid)

    d.form.addWidget(label('Tematy badań (1–3 klikalne tagi widoczne na mapie badań)', 11, MUTED, True))
    tags_widget = TagChipsWidget(cur.get('themes', []), max_items=3)
    d.form.addWidget(tags_widget)

    d.form.addWidget(label('Cytat / wiadomość do kandydata', 11, MUTED, True))
    d.form.addWidget(quote_inp)

    bio_grid = QGridLayout()
    bio_grid.setSpacing(10)
    bio_grid.addWidget(label('Opis sylwetki (bio)', 11, MUTED, True), 0, 0)
    bio_grid.addWidget(label('Przykładowe zajęcia', 11, MUTED, True), 0, 1)
    bio_inp = QTextEdit(); bio_inp.setFixedHeight(64); bio_inp.setPlainText(cur.get('bio', ''))
    ex_inp = QTextEdit(); ex_inp.setFixedHeight(64); ex_inp.setPlainText(cur.get('exercise', ''))
    bio_grid.addWidget(bio_inp, 1, 0)
    bio_grid.addWidget(ex_inp, 1, 1)
    d.form.addLayout(bio_grid)

    set_portrait_mode(state['mode'])

    def save():
        tags = tags_widget.values()
        if not 1 <= len(tags) <= 3:
            QMessageBox.warning(d, 'Tematy badań', 'Dodaj od 1 do 3 krótkich tematów badań.')
            return
        try:
            sem_val = int(sem_inp.text().strip())
        except ValueError:
            sem_val = 0
        if not 1 <= sem_val <= 10:
            QMessageBox.warning(d, 'Semestr', 'Podaj semestr z zakresu 1–10.')
            return
        people = deepcopy(lect['people'])
        if is_new:
            slug = re.sub(r'[^a-z0-9]+', '-', name_inp.text().strip().lower()).strip('-')[:24] or 'wykladowca'
            used = {p['id'] for p in people}
            pid = slug
            n = 2
            while pid in used:
                pid = f'{slug}-{n}'
                n += 1
        else:
            pid = cur['id']
        entry = {
            'id': pid,
            'faculty': fac_combo.currentData(),
            'name': name_inp.text().strip(),
            'focus': focus_inp.text().strip(),
            'course': course_inp.text().strip(),
            'program': prog_inp.text().strip(),
            'semester': sem_val,
            'bio': bio_inp.toPlainText().strip(),
            'exercise': ex_inp.toPlainText().strip(),
            'themes': tags,
            'works': [{'kind': wkind_inp.text().strip() or 'Publikacja', 'title': wtitle_inp.text().strip()}],
            'quote': quote_inp.text().strip(),
            'avatar': av_gallery.value(),
            'photo': photo_picker.value() if state['mode'] == 'photo' else '',
        }
        if is_new:
            people.append(entry)
        else:
            for idx, p in enumerate(people):
                if p['id'] == pid:
                    people[idx] = entry
                    break
        host.mutate({
            'action': 'admin_update_editorial',
            'section': 'lecturers',
            'payload': {'radon_url': lect['repository']['url'], 'people': people},
        }, d)

    d.buttons.addWidget(button('Dodaj sylwetkę' if is_new else 'Zapisz sylwetkę', save))
    d.resize(840, 760)
    d.exec()


def open_radon_link_dialog(host):
    """Otwiera okno edycji adresu HTTPS repozytorium RAD-on / POL-on widocznego na stronie wykładowców."""
    lect = deepcopy(host.editorial_data()['lecturers'])
    d = dialog(host, 'Link do repozytorium RAD-on / POL-on',
               'Adres publicznego źródła dorobku wyświetlany w zakładce „Poznaj wykładowców”.', 620)
    d.form.addWidget(label('Adres HTTPS (RAD-on / POL-on)', 12, NAVY, True))
    url_row = UrlFieldRow(lect['repository']['url'], 'https://radon.nauka.gov.pl/')
    d.form.addWidget(url_row)

    def save():
        host.mutate({
            'action': 'admin_update_editorial',
            'section': 'lecturers',
            'payload': {'radon_url': url_row.text(), 'people': lect['people']},
        }, d)

    d.buttons.addWidget(button('Zapisz link', save))
    d.exec()


def open_dorm_edit_dialog(host, dorm):
    """Otwiera edycję domu studenckiego DS1–DS4 bezpośrednio z zakładki Akademiki."""
    closed = bool(host.data.get('campaign', {}).get('closed'))
    d = dialog(host, f"Edycja akademika · {dorm['code']}",
               'Nazwa, adres i opis domu widoczne w portalu kandydata.', 640)
    grid = QGridLayout()
    grid.setSpacing(10)
    grid.addWidget(label('Nazwa akademika', 11, MUTED, True), 0, 0)
    grid.addWidget(label('Liczba miejsc', 11, MUTED, True), 0, 1)
    name_inp = QLineEdit()
    _set_line(name_inp, dorm['name'])
    name_inp.setMaxLength(50)
    name_inp.setAccessibleName('Nazwa akademika')
    seats_inp = _int_field(dorm['seats'], 1, 5000, width=120)
    seats_inp.setAccessibleName('Liczba miejsc')
    seats_inp.setEnabled(not closed)
    grid.addWidget(name_inp, 1, 0)
    grid.addWidget(seats_inp, 1, 1)
    d.form.addLayout(grid)
    if closed:
        d.form.addWidget(label('Liczba miejsc jest zablokowana po przydziale w tej edycji.', 11, '#8A550B', wrap=True))
    d.form.addWidget(label('Adres', 11, MUTED, True))
    addr_inp = QLineEdit()
    _set_line(addr_inp, dorm['address'])
    addr_inp.setMaxLength(150)
    addr_inp.setAccessibleName('Adres akademika')
    d.form.addWidget(addr_inp)
    d.form.addWidget(label('Opis akademika', 11, MUTED, True))
    desc_inp = QTextEdit()
    desc_inp.setFixedHeight(86)
    desc_inp.setPlainText(dorm['description'])
    desc_inp.setAccessibleName('Opis akademika')
    d.form.addWidget(desc_inp)

    def save():
        try:
            seats_val = int(seats_inp.text().strip())
        except ValueError:
            QMessageBox.warning(d, 'Liczba miejsc', 'Podaj dodatnią liczbę miejsc (1–5000).')
            return
        host.mutate({
            'action': 'admin_update_dormitory',
            'code': dorm['code'],
            'name': name_inp.text().strip(),
            'address': addr_inp.text().strip(),
            'description': desc_inp.toPlainText().strip(),
            'seats': seats_val,
        }, d)

    d.buttons.addWidget(button('Zapisz zmiany akademika', save))
    d.exec()


def _to_qdt(iso_str):
    dt = datetime.fromisoformat(str(iso_str).replace('Z', '+00:00')).astimezone()
    return QDateTime(dt.year, dt.month, dt.day, dt.hour, dt.minute, 0)


def _from_qdt(qdt):
    return qdt.toString('yyyy-MM-dd HH:mm')


def open_schedule_edit_dialog(host):
    """Otwiera edytor nazwy edycji oraz dat tur z natywnymi polami kalendarza (z poszanowaniem reguły F04)."""
    camp = host.data['campaign']
    can_sched = bool(camp.get('can_edit_schedule'))
    closed = bool(camp.get('closed'))
    d = dialog(host, 'Edycja naboru i harmonogramu tur',
               'Zmień nazwę edycji lub dopasuj terminy tur za pomocą kalendarza (przed startem 1. tury, zgodnie z F04).',
               860)
    name_row = box(horizontal=True, spacing=8)
    name_row.addWidget(label('Nazwa edycji:', 12, NAVY, True))
    name_inp = QLineEdit(); _set_line(name_inp, camp['name'])
    name_inp.setEnabled(not closed)
    name_row.addWidget(name_inp, 1)
    d.form.addLayout(name_row)

    # Kalendarze dat są odblokowane tylko w fazie planowania przed startem 1. tury (reguła F04).
    status_pill = chip(
        'Edycja zamknięta — tylko podgląd' if closed else (
            'Faza planowania — kalendarze tur są odblokowane' if can_sched else
            'Nabór w toku — daty tur zablokowane (reguła F04)'
        ),
        '#0F6A58' if can_sched else '#8A550B',
        '#E6F7F1' if can_sched else '#FFF5E2',
    )
    d.form.addWidget(status_pill, alignment=Qt.AlignmentFlag.AlignLeft)

    grid = QGridLayout()
    grid.setSpacing(8)
    for col, hdr in enumerate(('Stopień i tura', 'Start zapisów', 'Koniec zapisów', 'Koniec tury')):
        grid.addWidget(label(hdr, 11, MUTED, True), 0, col)

    pickers = []
    for row_idx, r in enumerate(camp['rounds'], 1):
        grid.addWidget(label(f"{DEGREE_LABELS.get(r['degree'], r['degree'])} · Tura {r['number']}", 12, NAVY, True), row_idx, 0)
        row_ctrls = {}
        for col_idx, key in enumerate(('start', 'application_end', 'end'), 1):
            dt_edit = QDateTimeEdit(_to_qdt(r[key]))
            dt_edit.setDisplayFormat('yyyy-MM-dd HH:mm')
            dt_edit.setCalendarPopup(True)
            dt_edit.setEnabled(can_sched)
            dt_edit.setMinimumWidth(165)
            grid.addWidget(dt_edit, row_idx, col_idx)
            row_ctrls[key] = dt_edit
        pickers.append((r['id'], row_ctrls))
    d.form.addLayout(grid)

    if can_sched:
        d.form.addWidget(label('Wskazówka F04: ostatnia tura I stopnia, II stopnia i studiów podyplomowych musi kończyć się o tej samej dacie i godzinie.', 11, MUTED, wrap=True))

    def save():
        payload = {
            'action': 'admin_update_campaign_schedule',
            'campaign_id': camp['id'],
            'name': name_inp.text().strip(),
        }
        if can_sched:
            payload['rounds'] = [
                {
                    'id': rid,
                    'start': _from_qdt(ctrls['start'].dateTime()),
                    'application_end': _from_qdt(ctrls['application_end'].dateTime()),
                    'end': _from_qdt(ctrls['end'].dateTime()),
                }
                for rid, ctrls in pickers
            ]
        host.mutate(payload, d)

    if not closed:
        d.buttons.addWidget(button('Zapisz edycję i harmonogram' if can_sched else 'Zapisz nazwę edycji', save))
    d.resize(860, 560)
    d.exec()


def open_hero_edit_dialog(host, section_key):
    """Otwiera edytor banera głównego (zdjęcie, nagłówek, podtytuł i autorstwo) dla stron Odkryj PK, Życie na PK i Kraków."""
    titles = {'discover': 'Odkryj PK', 'campus': 'Życie na PK', 'krakow': 'Poznaj Kraków'}
    defaults = {'discover': 'kampus-pk.jpg', 'campus': 'kampus-pk.jpg', 'krakow': 'krakow/panorama.jpg'}
    data = deepcopy(host.editorial_data()[section_key])
    hero = data.get('hero') or {}
    d = dialog(host, f"Edycja banera · {titles[section_key]}",
               'Zmień zdjęcie w tle nagłówka, tytuł oraz tekst wprowadzający widoczny dla kandydatów.', 780)
    d.form.addWidget(label('Zdjęcie banera', 12, NAVY, True))
    picker = ImagePickerWidget(
        host, kind='banner', current=hero.get('image', defaults[section_key]),
        default_ref=defaults[section_key],
    )
    d.form.addWidget(picker)
    d.form.addWidget(label('Tytuł banera', 12, NAVY, True))
    t_inp = QLineEdit(); _set_line(t_inp, hero.get('title', ''))
    d.form.addWidget(t_inp)
    d.form.addWidget(label('Podtytuł / wprowadzenie', 12, NAVY, True))
    sub_inp = QTextEdit(); sub_inp.setFixedHeight(74); sub_inp.setPlainText(hero.get('subtitle', ''))
    d.form.addWidget(sub_inp)

    c_grid = QGridLayout(); c_grid.setSpacing(10)
    c_grid.addWidget(label('Podpis autora / licencji (opcjonalnie)', 11, MUTED, True), 0, 0)
    c_grid.addWidget(label('Link do źródła zdjęcia (opcjonalnie)', 11, MUTED, True), 0, 1)
    ct_inp = QLineEdit(); _set_line(ct_inp, hero.get('credit_text', ''))
    cu_inp = UrlFieldRow(hero.get('credit_url', ''), 'https://…')
    c_grid.addWidget(ct_inp, 1, 0)
    c_grid.addWidget(cu_inp, 1, 1)
    d.form.addLayout(c_grid)

    def on_pick(ref):
        if picker.last_credit:
            _set_line(ct_inp, picker.last_credit)
        elif ref.startswith('media/'):
            _set_line(ct_inp, '')
            cu_inp.setText('')

    picker.changed.connect(on_pick)

    def save():
        data['hero'] = {
            'title': t_inp.text().strip(),
            'subtitle': sub_inp.toPlainText().strip(),
            'image': picker.value() or defaults[section_key],
            'credit_text': ct_inp.text().strip(),
            'credit_url': cu_inp.text(),
        }
        host.mutate({'action': 'admin_update_editorial', 'section': section_key, 'payload': data}, d)

    d.buttons.addWidget(button('Zapisz baner', save))
    d.exec()


def open_guide_links_dialog(host, section_key):
    """Otwiera edytor szybkich linków dla stron Odkryj PK, Życie na PK lub Poznaj Kraków."""
    specs = {
        'discover': ('Linki „Zaplanuj studia” (Odkryj PK)', [
            ('informator_url', 'Informator PDF'), ('syllabus_url', 'Programy i sylabusy'),
            ('pg_source', 'Oferta podyplomowa'), ('fees_url', 'Oficjalne opłaty PK'),
        ]),
        'campus': ('Linki główne (Życie na PK)', [
            ('campus_url', 'Kampusy Politechniki'), ('campus_map', 'Mapa kampusów'),
        ]),
        'krakow': ('Linki miejskie (Poznaj Kraków)', [
            ('tourism_url', 'Przewodnik miejski'), ('city_map_url', 'Mapa miasta'),
        ]),
    }
    title, fields_spec = specs[section_key]
    data = deepcopy(host.editorial_data()[section_key])
    d = dialog(host, title, 'Wszystkie linki muszą zaczynać się od https://.', 680)
    inputs = {}
    for key, lbl in fields_spec:
        d.form.addWidget(label(lbl, 11, MUTED, True))
        row = UrlFieldRow(data['links'].get(key, ''))
        inputs[key] = row
        d.form.addWidget(row)

    def save():
        data['links'] = {k: row.text() for k, row in inputs.items()}
        host.mutate({'action': 'admin_update_editorial', 'section': section_key, 'payload': data}, d)

    d.buttons.addWidget(button('Zapisz linki', save))
    d.exec()


def open_guide_card_dialog(host, section_key, card_index=None):
    """Dodaje lub edytuje pojedynczą kartę informacyjną na stronie Odkryj PK lub Życie na PK."""
    data = deepcopy(host.editorial_data()[section_key])
    is_new = card_index is None
    cur = data['cards'][card_index] if not is_new else {'title': '', 'description': '', 'action': 'Zobacz więcej', 'url': 'https://pk.edu.pl/'}
    d = dialog(host, 'Nowa karta' if is_new else f"Edycja karty · {cur['title']}",
               'Zmiany pojawią się od razu w portalu webowym i aplikacji desktopowej.', 660)
    grid = QGridLayout(); grid.setSpacing(10)
    grid.addWidget(label('Tytuł karty', 11, MUTED, True), 0, 0)
    grid.addWidget(label('Tekst przycisku', 11, MUTED, True), 0, 1)
    t_inp = QLineEdit(); _set_line(t_inp, cur.get('title', ''))
    a_inp = QLineEdit(); _set_line(a_inp, cur.get('action', ''))
    grid.addWidget(t_inp, 1, 0); grid.addWidget(a_inp, 1, 1)
    d.form.addLayout(grid)
    d.form.addWidget(label('Link docelowy (https://)', 11, MUTED, True))
    u_inp = UrlFieldRow(cur.get('url', ''))
    d.form.addWidget(u_inp)
    d.form.addWidget(label('Opis karty', 11, MUTED, True))
    desc_inp = QTextEdit(); desc_inp.setFixedHeight(84); desc_inp.setPlainText(cur.get('description', ''))
    d.form.addWidget(desc_inp)

    def save():
        item = {
            'title': t_inp.text().strip(),
            'action': a_inp.text().strip(),
            'url': u_inp.text(),
            'description': desc_inp.toPlainText().strip(),
        }
        if is_new:
            data['cards'].append(item)
        else:
            data['cards'][card_index] = item
        host.mutate({'action': 'admin_update_editorial', 'section': section_key, 'payload': data}, d)

    d.buttons.addWidget(button('Dodaj kartę' if is_new else 'Zapisz kartę', save))
    d.exec()


def open_krakow_place_dialog(host, section_idx, place_idx=None):
    """Dodaje lub edytuje miejsce w przewodniku po Krakowie z własnym zdjęciem lub grafiką z biblioteki."""
    data = deepcopy(host.editorial_data()['krakow'])
    sec = data['sections'][section_idx]
    is_new = place_idx is None
    cur = sec['places'][place_idx] if not is_new else {
        'slug': '', 'image': 'krakow/rynek.jpg', 'title': '', 'description': '',
        'action': 'Zobacz miejsce', 'url': 'https://www.krakow.pl/',
        'credit_author': '', 'credit_license': '', 'credit_source': '', 'credit_license_url': '',
    }
    d = dialog(host, 'Nowe miejsce w Krakowie' if is_new else f"Edycja miejsca · {cur['title']}",
               f"Sekcja: {sec['title']} — możesz wgrać własne zdjęcie albo wybrać z biblioteki.", 760)
    d.form.addWidget(label('Zdjęcie miejsca', 12, NAVY, True))
    picker = ImagePickerWidget(
        host, kind='photo', current=cur.get('image', 'krakow/rynek.jpg'), default_ref='krakow/rynek.jpg',
    )
    d.form.addWidget(picker)

    grid = QGridLayout(); grid.setSpacing(10)
    grid.addWidget(label('Nazwa miejsca', 11, MUTED, True), 0, 0)
    grid.addWidget(label('Tekst przycisku', 11, MUTED, True), 0, 1)
    t_inp = QLineEdit(); _set_line(t_inp, cur.get('title', ''))
    a_inp = QLineEdit(); _set_line(a_inp, cur.get('action', ''))
    grid.addWidget(t_inp, 1, 0); grid.addWidget(a_inp, 1, 1)
    d.form.addLayout(grid)

    d.form.addWidget(label('Link docelowy (https://)', 11, MUTED, True))
    u_inp = UrlFieldRow(cur.get('url', ''))
    d.form.addWidget(u_inp)

    d.form.addWidget(label('Opis miejsca', 11, MUTED, True))
    desc_inp = QTextEdit(); desc_inp.setFixedHeight(78); desc_inp.setPlainText(cur.get('description', ''))
    d.form.addWidget(desc_inp)

    c_grid = QGridLayout(); c_grid.setSpacing(8)
    c_grid.addWidget(label('Autor zdjęcia (opcjonalnie)', 11, MUTED, True), 0, 0)
    c_grid.addWidget(label('Licencja (opcjonalnie)', 11, MUTED, True), 0, 1)
    ca_inp = QLineEdit(); _set_line(ca_inp, cur.get('credit_author', ''))
    cl_inp = QLineEdit(); _set_line(cl_inp, cur.get('credit_license', ''))
    c_grid.addWidget(ca_inp, 1, 0); c_grid.addWidget(cl_inp, 1, 1)
    d.form.addLayout(c_grid)

    def on_pick(ref):
        if ref.startswith('media/'):
            _set_line(ca_inp, '')
            _set_line(cl_inp, '')

    picker.changed.connect(on_pick)

    def save():
        slug = cur.get('slug') or re.sub(r'[^a-z0-9]+', '-', t_inp.text().strip().lower()).strip('-')[:24] or 'miejsce'
        item = {
            'slug': slug,
            'image': picker.value() or 'krakow/rynek.jpg',
            'title': t_inp.text().strip(),
            'action': a_inp.text().strip(),
            'url': u_inp.text(),
            'description': desc_inp.toPlainText().strip(),
            'credit_author': ca_inp.text().strip(),
            'credit_license': cl_inp.text().strip(),
            'credit_source': cur.get('credit_source', '') if picker.value() == cur.get('image') else '',
            'credit_license_url': cur.get('credit_license_url', '') if picker.value() == cur.get('image') else '',
        }
        if is_new:
            sec['places'].append(item)
        else:
            sec['places'][place_idx] = item
        host.mutate({'action': 'admin_update_editorial', 'section': 'krakow', 'payload': data}, d)

    d.buttons.addWidget(button('Dodaj miejsce' if is_new else 'Zapisz miejsce', save))
    d.exec()


def open_slide_edit_dialog(host, slide_idx=None):
    """Dodaje lub edytuje slajd w karuzeli na pulpicie kandydata."""
    slides = deepcopy(host.editorial_data().get('slides') or [])
    is_new = slide_idx is None
    cur = slides[slide_idx] if not is_new else {'image': 'kampus-pk.jpg', 'title': '', 'credit': ''}
    d = dialog(host, 'Nowy slajd na Pulpicie' if is_new else f"Edycja slajdu · {cur.get('title', '')}",
               'Slajdy wyświetlają się w karuzeli „Studiuj na Polibudzie” na pulpicie kandydata.', 740)
    d.form.addWidget(label('Grafika slajdu', 12, NAVY, True))
    picker = ImagePickerWidget(
        host, kind='banner', current=cur.get('image') or cur.get('path') or 'kampus-pk.jpg',
        default_ref='kampus-pk.jpg',
    )
    d.form.addWidget(picker)
    d.form.addWidget(label('Tytuł slajdu', 12, NAVY, True))
    t_inp = QLineEdit(); _set_line(t_inp, cur.get('title', ''))
    t_inp.setPlaceholderText('np. Kampania #StudiujNaPolibudzie')
    d.form.addWidget(t_inp)
    d.form.addWidget(label('Podpis / źródło (opcjonalnie)', 12, NAVY, True))
    c_inp = QLineEdit(); _set_line(c_inp, cur.get('credit', ''))
    d.form.addWidget(c_inp)

    def on_pick(ref):
        if picker.last_credit and not c_inp.text().strip():
            _set_line(c_inp, picker.last_credit)

    picker.changed.connect(on_pick)

    def save():
        item = {
            'image': picker.value() or 'kampus-pk.jpg',
            'title': t_inp.text().strip(),
            'credit': c_inp.text().strip(),
        }
        if is_new:
            slides.append(item)
        else:
            slides[slide_idx] = item
        host.mutate({'action': 'admin_update_editorial', 'section': 'slides', 'payload': {'slides': slides}}, d)

    d.buttons.addWidget(button('Dodaj slajd' if is_new else 'Zapisz slajd', save))
    d.exec()
