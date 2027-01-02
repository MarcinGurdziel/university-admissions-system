"""Pomocnicze narzędzie kadrowania zdjęć na potrzeby banerów, kart miejsc i karuzeli w aplikacji desktopowej.

Zapewnia równomierne wypełnienie prostokąta zdjęciem bez zniekształcania jego proporcji
(odpowiednik reguły CSS object-fit: cover). Jest używane m.in. przez krakow.py, lecturers.py,
dashboard.py oraz podglądy grafik w cms_dialogs.py.
"""
from PySide6.QtCore import QRectF


def draw_cover(painter, area, photo, *, horizontal_focus=.5):
    """Rysuje bitmapę wypełniającą cały prostokąt (odpowiednik CSS object-fit: cover) z zadanym kadrem poziomym."""
    if photo.isNull() or area.isEmpty():
        return
    # Wybieramy większą skalę z obu osi, aby obraz wypełnił cały kadr bez pustych marginesów.
    scale = max(area.width() / photo.width(), area.height() / photo.height())
    width, height = area.width() / scale, area.height() / scale
    source = QRectF((photo.width() - width) * horizontal_focus, (photo.height() - height) / 2, width, height)
    painter.drawPixmap(area, photo, source)
