"""Podstrona przewodnika „Poznaj Kraków” z kartami miejsc, atrybucją zdjęć i kontekstową edycją CMS.

Umożliwia administratorowi podgląd oraz bezpośrednią edycję wizualną panoramy, linków miejskich
i listy krakowskich miejsc (w tym dodawanie, zmianę kolejności i wgrywanie zdjęć).
Korzysta z banera PhotoHero (discover.py), okien edycji z cms_dialogs.py oraz bufora grafik z media.py.
"""
from copy import deepcopy
from html import escape

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QFrame, QGridLayout, QMessageBox, QWidget

from admissions.content import (KRAKOW_CITY_MAP as CITY_MAP, KRAKOW_PLACES as PLACES,
                                KRAKOW_TOURISM as TOURISM, krakow_credits)
from .discover import PhotoHero, credit_label, website
from .media import load_editorial_pixmap
from .photos import draw_cover
from .widgets import MUTED, NAVY, box, button, card, chip, label


def place_credit(place, fallback_credits):
    """Buduje etykietę z autorem i licencją zdjęcia miejsca (z zapasowym odczytem metadanych wbudowanych)."""
    author = place.get('credit_author', '')
    lic = place.get('credit_license', '')
    src = place.get('credit_source', '')
    lic_url = place.get('credit_license_url', '')
    if not author and not lic and place.get('image') == f"krakow/{place.get('slug', '')}.jpg":
        meta = fallback_credits.get(place.get('slug', '')) or {}
        author, lic, src, lic_url = meta.get('author', ''), meta.get('license', ''), meta.get('source', ''), meta.get('license_url', '')
    if not author and not lic:
        return None
    parts = []
    if author:
        parts.append(f'<a href="{escape(src)}">{escape(author)}</a>' if src else escape(author))
    if lic:
        parts.append(f'<a href="{escape(lic_url)}">{escape(lic)}</a>' if lic_url else escape(lic))
    item = label('', 10, MUTED, wrap=True)
    item.setTextFormat(Qt.TextFormat.RichText)
    item.setText(' · '.join(parts))
    item.setOpenExternalLinks(True)
    item.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return item


class PlacePhoto(QWidget):
    """Zaokrąglony podgląd zdjęcia miejsca w Krakowie z kadrowaniem typu cover."""

    def __init__(self, image_ref, title, client=None):
        super().__init__()
        self.photo = load_editorial_pixmap(client, image_ref, 'krakow/rynek.jpg')
        self.setFixedHeight(146)
        self.setAccessibleName(f'Zdjęcie · {title}')

    def paintEvent(self, event):
        """Rysuje zaokrąglone zdjęcie miejsca wypełniające całą ramkę bez zniekształcania proporcji."""
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(area, 9, 9)
        painter.setClipPath(shape)
        painter.fillRect(area, QColor('#E3EBF5'))
        draw_cover(painter, area, self.photo)


def show_krakow(content, krakow_data=None, *, client=None, admin_host=None):
    """Wypełnia układ strony „Poznaj Kraków” banerem, sekcjami miejsc i opcjonalnym paskiem edycji CMS."""
    data = krakow_data or {}
    links = data.get('links') or {}
    tourism_url = links.get('tourism_url') or TOURISM
    city_map_url = links.get('city_map_url') or CITY_MAP
    credits = krakow_credits()
    pano = credits.get('panorama') or {}
    hero_data = data.get('hero') or {
        'title': 'Poznaj Kraków',
        'subtitle': 'Od Rynku i Wawelu po spacery nad Wisłą i widok z Kopca Krakusa.',
        'image': 'krakow/panorama.jpg',
        'credit_text': f"{pano.get('author', '')} · {pano.get('license', '')}".strip(' ·'),
        'credit_url': pano.get('source', ''),
    }

    editing = bool(admin_host and getattr(admin_host, 'cms_edit_mode', False))
    if admin_host is not None:
        from .cms_dialogs import open_guide_links_dialog, open_hero_edit_dialog, open_krakow_place_dialog
        bar = QFrame()
        bar.setObjectName('cmsBar')
        bar.setProperty('editing', editing)
        bar_row = box(bar, horizontal=True, margins=10, spacing=8)
        bar_row.addWidget(chip('TRYB EDYCJI AKTYWNY' if editing else 'PODGLĄD PORTALU · POZNAJ KRAKÓW',
                               NAVY if editing else MUTED, '#D8E8FA' if editing else '#EAEFF5'))
        bar_row.addStretch()

        def flip():
            admin_host.cms_edit_mode = not bool(getattr(admin_host, 'cms_edit_mode', False))
            admin_host.navigate('krakow')

        if editing:
            bar_row.addWidget(button('Edytuj baner i panoramę', lambda: open_hero_edit_dialog(admin_host, 'krakow'), secondary=True))
            bar_row.addWidget(button('Edytuj linki miejskie', lambda: open_guide_links_dialog(admin_host, 'krakow'), secondary=True))
            def reset_krk():
                if QMessageBox.question(admin_host, 'Przywróć domyślne', 'Przywrócić domyślną treść i zdjęcia „Poznaj Kraków”?') == QMessageBox.StandardButton.Yes:
                    admin_host.mutate({'action': 'admin_reset_editorial', 'section': 'krakow'})
            bar_row.addWidget(button('Przywróć domyślne', reset_krk, secondary=True))
            bar_row.addWidget(button('Zakończ edycję', flip))
        else:
            bar_row.addWidget(button('Edytuj tę stronę', flip))
        content.addWidget(bar)

    hero_img = hero_data.get('image') or 'krakow/panorama.jpg'
    hero = PhotoHero(
        hero_data.get('title') or 'Poznaj Kraków',
        hero_data.get('subtitle') or 'Od Rynku i Wawelu po spacery nad Wisłą i widok z Kopca Krakusa.',
        hero_img,
        [website('Przewodnik miejski', tourism_url), website('Mapa miasta', city_map_url)],
        height=260, accent='#147D69', client=client,
    )
    if hero_img == 'krakow/panorama.jpg' and not hero.photo.isNull():
        # Domyślną panoramę kadrujemy tak, by wyeksponować linię Wawelu i Wisły zamiast pustego nieba.
        source = hero.photo
        sky_margin = round(source.height() * .18)
        hero.photo = source.copy(0, sky_margin, round(source.width() * .53), source.height() - sky_margin)
    hero.setFixedHeight(260)
    content.addWidget(hero)
    if hero_data.get('credit_text'):
        content.addWidget(credit_label(hero_data.get('credit_text', ''), hero_data.get('credit_url', '')))

    if data.get('sections'):
        sections = data['sections']
    else:
        sections = [
            {
                'title': s_title,
                'places': [
                    {'slug': sl, 'image': f'krakow/{sl}.jpg', 'title': ti, 'description': de, 'action': ac, 'url': ur}
                    for sl, ti, de, ac, ur in places
                ],
            }
            for s_title, places in PLACES
        ]

    def move_place(s_idx, p_idx, delta):
        krk = deepcopy(admin_host.editorial_data()['krakow'])
        plist = krk['sections'][s_idx]['places']
        new_idx = p_idx + delta
        if not (0 <= new_idx < len(plist)):
            return
        plist[p_idx], plist[new_idx] = plist[new_idx], plist[p_idx]
        admin_host.mutate({'action': 'admin_update_editorial', 'section': 'krakow', 'payload': krk})

    def delete_place(s_idx, p_idx):
        krk = deepcopy(admin_host.editorial_data()['krakow'])
        plist = krk['sections'][s_idx]['places']
        if len(plist) <= 1:
            QMessageBox.information(admin_host, 'Usuwanie miejsca', 'W sekcji musi pozostać co najmniej jedno miejsce.')
            return
        title = plist[p_idx].get('title', 'miejsce')
        if QMessageBox.question(admin_host, 'Usuń miejsce', f'Usunąć miejsce „{title}”?') != QMessageBox.StandardButton.Yes:
            return
        plist.pop(p_idx)
        admin_host.mutate({'action': 'admin_update_editorial', 'section': 'krakow', 'payload': krk})

    for s_idx, sec in enumerate(sections):
        sec_hdr = box(horizontal=True, spacing=10)
        sec_hdr.addWidget(label(sec['title'], 21, NAVY, True), 1)
        if editing:
            from .cms_dialogs import open_krakow_place_dialog
            sec_hdr.addWidget(button('+ Dodaj miejsce', lambda _=False, si=s_idx: open_krakow_place_dialog(admin_host, si), secondary=True))
        content.addLayout(sec_hdr)

        grid = QGridLayout()
        grid.setSpacing(16)
        places = sec['places']
        for p_idx, place in enumerate(places):
            panel, body = card(13)
            body.setSpacing(8)
            img_ref = place.get('image') or f"krakow/{place.get('slug', 'rynek')}.jpg"
            body.addWidget(PlacePhoto(img_ref, place['title'], client=client))
            cred = place_credit(place, credits)
            if cred is not None:
                body.addWidget(cred)
            body.addWidget(label(place['title'], 18, NAVY, True, True))
            body.addWidget(label(place['description'], 13, MUTED, wrap=True))
            body.addStretch()
            link = website(place['action'], place['url'])
            link.setAccessibleName(f"{place['action']} · {place['title']}")
            body.addWidget(link)
            if editing:
                from .cms_dialogs import open_krakow_place_dialog
                ctrl = box(horizontal=True, spacing=5)
                b_up = button('‹', lambda _=False, si=s_idx, pi=p_idx: move_place(si, pi, -1), secondary=True)
                b_dn = button('›', lambda _=False, si=s_idx, pi=p_idx: move_place(si, pi, 1), secondary=True)
                b_up.setProperty('compact', True); b_dn.setProperty('compact', True)
                b_up.setFixedWidth(32); b_dn.setFixedWidth(32)
                b_up.setToolTip('Przesuń wcześniej'); b_dn.setToolTip('Przesuń później')
                b_up.setEnabled(p_idx > 0); b_dn.setEnabled(p_idx < len(places) - 1)
                ctrl.addWidget(b_up)
                ctrl.addWidget(b_dn)
                ctrl.addWidget(button('Edytuj', lambda _=False, si=s_idx, pi=p_idx: open_krakow_place_dialog(admin_host, si, pi), secondary=True), 1)
                ctrl.addWidget(button('Usuń', lambda _=False, si=s_idx, pi=p_idx: delete_place(si, pi), danger=True))
                body.addLayout(ctrl)
            col = p_idx % 3
            grid.setColumnStretch(col, 1)
            grid.addWidget(panel, p_idx // 3, col)
        content.addLayout(grid)
    content.addStretch()
