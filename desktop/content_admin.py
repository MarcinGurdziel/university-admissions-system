"""Centrum zarządzania treściami i mediami portalu w zakładce „Administracja -> Treści i katalog”.

Zapewnia administratorowi jedno miejsce do szybkiego przejścia w tryb wizualnej edycji stron
(Odkryj PK, Życie na PK, Poznaj Kraków, Wykładowcy, Kierunki), zarządzania karuzelą slajdów
na pulpicie oraz aktualizacji oficjalnych linków uczelnianych i planów zajęć wydziałów.
Współpracuje z oknami dialogowymi z cms_dialogs.py oraz ładowarką mediów z media.py.
"""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QMessageBox, QWidget

from .cms_dialogs import (
    ImagePreviewBox, UrlFieldRow, open_schedule_edit_dialog, open_slide_edit_dialog,
)
from .media import load_editorial_pixmap
from .widgets import MUTED, NAVY, box, button, card, label, line_icon

LINK_FIELDS = (
    ('accounts', 'Aktywacja konta PK'),
    ('delta', 'System Delta'),
    ('adapciak', 'Adapciak'),
    ('schedules', 'Informacje dla studentów'),
    ('library_url', 'Biblioteka PK'),
    ('housing_url', 'Akademiki PK'),
    ('housing_fees', 'Cennik akademików'),
    ('housing_map', 'Osiedle i mapa'),
    ('podcast', 'Podcast YouTube'),
    ('podcast_spotify', 'Podcast Spotify'),
    ('facebook', 'Facebook PK'),
    ('instagram', 'Instagram PK'),
    ('pk_media', 'Media PK'),
    ('radio', 'Radio Nowinki'),
)


def build_content_admin_tab(host, parent_layout=None):
    """Buduje zakładkę zarządzania treściami: skróty edycji na stronach, karuzelę slajdów oraz oficjalne linki PK."""
    if parent_layout is None:
        root_widget = QWidget()
        root = box(root_widget, spacing=14)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
    else:
        root_widget = None
        root = parent_layout

    # 1. Skróty do kontekstowej edycji wizualnej bezpośrednio na stronach
    hub_card, hub_lay = card(18)
    hub_lay.setSpacing(12)
    hub_head = box(horizontal=True, spacing=10)
    ht = box(spacing=2)
    ht.addWidget(label('Edycja wizualna bezpośrednio na stronach', 19, NAVY, True))
    ht.addWidget(label('Kierunki, wykładowców, akademiki, harmonogram oraz strony z grafikami edytujesz teraz wprost na ich podglądzie.', 12, MUTED, wrap=True))
    hub_head.addLayout(ht, 1)

    def reset_all():
        if QMessageBox.question(
            host, 'Przywróć domyślne treści',
            'Przywrócić wszystkie treści redakcyjne (Odkryj PK, Życie na PK, Poznaj Kraków, slajdy, linki, wykładowców oraz opisy „O kierunku”) do ustawień domyślnych?'
        ) == QMessageBox.StandardButton.Yes:
            host.mutate({'action': 'admin_reset_editorial', 'section': 'all'})

    hub_head.addWidget(button('Przywróć wszystko domyślne', reset_all, secondary=True), 0, Qt.AlignmentFlag.AlignVCenter)
    hub_lay.addLayout(hub_head)

    def jump(page_key, *, edit_mode=False):
        if edit_mode:
            host.cms_edit_mode = True
        host.navigate(page_key)

    shortcuts = [
        ('catalog', 'Kierunki i ceny', 'Opisy, „O kierunku”, grafika nagłówkowa i czesne płatne', 'Otwórz katalog →', lambda: jump('catalog')),
        ('lecturers', 'Poznaj wykładowców', 'Sylwetki, zdjęcia portretowe, awatary, tagi badań i RAD-on', 'Edytuj sylwetki →', lambda: jump('lecturers')),
        ('discover', 'Odkryj PK', 'Baner główny, linki Informatora i kafelki ze zdjęciami', 'Edytuj stronę →', lambda: jump('discover', edit_mode=True)),
        ('campus', 'Życie na PK', 'Baner główny, mapa kampusów i karty życia studenckiego', 'Edytuj stronę →', lambda: jump('campus', edit_mode=True)),
        ('krakow', 'Poznaj Kraków', 'Panorama miasta, zdjęcia miejsc i dodawanie nowych punktów', 'Edytuj stronę →', lambda: jump('krakow', edit_mode=True)),
        ('housing', 'Akademiki i harmonogram', 'Domy studenckie DS1–DS4 oraz kalendarz tur (F04)', None, None),
    ]
    s_grid = QGridLayout()
    s_grid.setSpacing(10)
    for idx, (icon_key, title_txt, desc_txt, btn_txt, handler) in enumerate(shortcuts):
        tile = QFrame()
        tile.setObjectName('cmsShortcut')
        tl = box(tile, margins=12, spacing=6)
        hdr = box(horizontal=True, spacing=8)
        ic = label('')
        ic.setPixmap(line_icon(icon_key, NAVY).pixmap(18, 18))
        hdr.addWidget(ic)
        hdr.addWidget(label(title_txt, 14, NAVY, True), 1)
        tl.addLayout(hdr)
        tl.addWidget(label(desc_txt, 11, MUTED, wrap=True))
        tl.addStretch()
        if btn_txt is not None:
            tl.addWidget(button(btn_txt, handler, secondary=True))
        else:
            dual = box(horizontal=True, spacing=6)
            dual.addWidget(button('Akademiki →', lambda: jump('housing'), secondary=True), 1)
            dual.addWidget(button('Harmonogram', lambda: open_schedule_edit_dialog(host), secondary=True), 1)
            tl.addLayout(dual)
        s_grid.addWidget(tile, idx // 3, idx % 3)
        s_grid.setColumnStretch(idx % 3, 1)
    hub_lay.addLayout(s_grid)
    root.addWidget(hub_card)

    # 2. Slajdy karuzeli na pulpicie (miniatury, zmiana kolejności, przesyłanie grafik)
    slides_card, slides_lay = card(18)
    slides_lay.setSpacing(12)
    s_head = box(horizontal=True, spacing=10)
    st = box(spacing=2)
    st.addWidget(label('Karuzela na Pulpicie („Studiuj na Polibudzie”)', 19, NAVY, True))
    st.addWidget(label('Zarządzaj grafikami i tytułami slajdów wyświetlanych kandydatom w portalu webowym.', 12, MUTED, wrap=True))
    s_head.addLayout(st, 1)
    s_head.addWidget(button('+ Dodaj slajd', lambda: open_slide_edit_dialog(host, None)), 0, Qt.AlignmentFlag.AlignVCenter)

    def reset_slides():
        if QMessageBox.question(host, 'Przywróć slajdy', 'Przywrócić domyślne slajdy na Pulpicie?') == QMessageBox.StandardButton.Yes:
            host.mutate({'action': 'admin_reset_editorial', 'section': 'slides'})

    s_head.addWidget(button('Przywróć domyślne', reset_slides, secondary=True), 0, Qt.AlignmentFlag.AlignVCenter)
    slides_lay.addLayout(s_head)

    slides = host.editorial_data().get('slides') or []

    def move_slide(idx, delta):
        items = deepcopy(host.editorial_data().get('slides') or [])
        new_idx = idx + delta
        if not (0 <= new_idx < len(items)):
            return
        items[idx], items[new_idx] = items[new_idx], items[idx]
        host.mutate({'action': 'admin_update_editorial', 'section': 'slides', 'payload': {'slides': items}})

    def delete_slide(idx):
        items = deepcopy(host.editorial_data().get('slides') or [])
        # Karuzela na pulpicie nie może pozostać pusta — wymuszamy zachowanie minimum jednego slajdu.
        if len(items) <= 1:
            QMessageBox.information(host, 'Usuwanie slajdu', 'W karuzeli musi pozostać co najmniej jeden slajd.')
            return
        title = items[idx].get('title', 'slajd')
        if QMessageBox.question(host, 'Usuń slajd', f'Usunąć slajd „{title}”?') != QMessageBox.StandardButton.Yes:
            return
        items.pop(idx)
        host.mutate({'action': 'admin_update_editorial', 'section': 'slides', 'payload': {'slides': items}})

    sl_grid = QGridLayout()
    sl_grid.setSpacing(12)
    for idx, sl in enumerate(slides):
        tile = QFrame()
        tile.setObjectName('slideTile')
        tl = box(tile, margins=10, spacing=7)
        img_ref = sl.get('image') or sl.get('path') or 'kampus-pk.jpg'
        prev = ImagePreviewBox(None, 124)
        prev.set_pixmap(load_editorial_pixmap(host.client, img_ref, 'kampus-pk.jpg'))
        tl.addWidget(prev)
        tl.addWidget(label(sl.get('title') or f'Slajd {idx + 1}', 13, NAVY, True, True))
        if sl.get('credit'):
            tl.addWidget(label(sl['credit'], 10, MUTED, wrap=True))
        tl.addStretch()
        ctrl = box(horizontal=True, spacing=5)
        b_l = button('‹', lambda _=False, i=idx: move_slide(i, -1), secondary=True)
        b_r = button('›', lambda _=False, i=idx: move_slide(i, 1), secondary=True)
        b_l.setProperty('compact', True); b_r.setProperty('compact', True)
        b_l.setFixedWidth(32); b_r.setFixedWidth(32)
        b_l.setEnabled(idx > 0); b_r.setEnabled(idx < len(slides) - 1)
        ctrl.addWidget(b_l); ctrl.addWidget(b_r)
        ctrl.addWidget(button('Edytuj', lambda _=False, i=idx: open_slide_edit_dialog(host, i), secondary=True), 1)
        ctrl.addWidget(button('Usuń', lambda _=False, i=idx: delete_slide(i), danger=True))
        tl.addLayout(ctrl)
        sl_grid.addWidget(tile, idx // 3, idx % 3)
        sl_grid.setColumnStretch(idx % 3, 1)
    slides_lay.addLayout(sl_grid)
    root.addWidget(slides_card)

    # 3. Oficjalne linki uczelniane i plany zajęć wydziałów (z podglądem w przeglądarce)
    links = host.editorial_data()['links']
    links_card, links_lay = card(18)
    links_lay.setSpacing(10)
    links_lay.addWidget(label('Oficjalne linki uczelniane, media PK i plany zajęć', 19, NAVY, True))
    links_lay.addWidget(label('Każdy link musi zaczynać się od https:// — przycisk ↗ pozwala od razu otworzyć stronę i sprawdzić adres.', 12, MUTED, wrap=True))

    l_grid = QGridLayout()
    l_grid.setSpacing(10)
    link_inputs = {}
    for idx, (key, title_txt) in enumerate(LINK_FIELDS):
        cell = box(spacing=3)
        cell.addWidget(label(title_txt, 11, MUTED, True))
        row_inp = UrlFieldRow(links.get(key, ''))
        cell.addWidget(row_inp)
        link_inputs[key] = row_inp
        l_grid.addLayout(cell, idx // 2, idx % 2)
    links_lay.addLayout(l_grid)

    links_lay.addSpacing(6)
    links_lay.addWidget(label('Plany zajęć wydziałów (linki wdrożeniowe po przyjęciu)', 15, NAVY, True))
    p_grid = QGridLayout()
    p_grid.setSpacing(10)
    plan_inputs = {}
    plans = links.get('department_plans') or {}
    for idx, code in enumerate(sorted(plans.keys())):
        cell = box(spacing=3)
        cell.addWidget(label(f'Plan zajęć · {code}', 11, MUTED, True))
        row_inp = UrlFieldRow(plans[code])
        cell.addWidget(row_inp)
        plan_inputs[code] = row_inp
        p_grid.addLayout(cell, idx // 2, idx % 2)
    links_lay.addLayout(p_grid)

    btn_row = box(horizontal=True, spacing=8)

    def save_links():
        payload = {k: w.text() for k, w in link_inputs.items()}
        payload['department_plans'] = {c: w.text() for c, w in plan_inputs.items()}
        host.mutate({'action': 'admin_update_editorial', 'section': 'links', 'payload': payload})

    def reset_links():
        if QMessageBox.question(host, 'Przywróć linki', 'Przywrócić domyślne linki uczelniane i plany wydziałów?') == QMessageBox.StandardButton.Yes:
            host.mutate({'action': 'admin_reset_editorial', 'section': 'links'})

    btn_row.addWidget(button('Zapisz linki i plany', save_links))
    btn_row.addWidget(button('Przywróć domyślne linki', reset_links, secondary=True))
    btn_row.addStretch()
    links_lay.addLayout(btn_row)
    root.addWidget(links_card)

    return root_widget
