"""Offline'owy generator i widżet wyświetlania kodów QR dla aplikacji desktopowej.

Zamienia adres portalu webowego (tunelu HTTPS lub serwera w sieci lokalnej LAN) na czytelny
kod QR rysowany wektorowo, dzięki czemu kandydaci i członkowie komisji mogą szybko otworzyć
portal na telefonie. Wykorzystywany jest w zakładce „Administracja -> Portal i sieć” (pages.py).
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


class QrWidget(QWidget):
    """Widżet Qt rysujący wektorową macierz kodu QR na podstawie zadanego tekstu lub adresu URL."""

    def __init__(self, text='', size=152):
        super().__init__()
        self._text = ''
        self._matrix = []
        self.setFixedSize(size, size)
        self.set_text(text)

    def set_text(self, text):
        """Koduje podany tekst lub adres URL w macierz kodu QR (z obsługą pustego adresu i błędów)."""
        self._text = (text or '').strip()
        self._matrix = []
        self._empty_message = 'Kod QR pojawi się po ustawieniu adresu.'
        if self._text:
            try:
                import segno
                self._matrix = segno.make_qr(self._text, error='m').matrix
            except ImportError:
                self._empty_message = 'Kod QR wymaga aktualnego pakietu aplikacji.'
            except ValueError:
                self._empty_message = 'Adresu nie udało się zakodować. Użyj przycisku kopiowania linku.'
        self.setAccessibleName(f'Kod QR: {self._text}' if self._text else 'Kod QR')
        self.setToolTip(self._text)
        self.update()

    def paintEvent(self, event):
        """Rysuje białą ramkę z marginesem ciszy (quiet zone) i modułami kodu QR lub komunikatem zastępczym."""
        painter = QPainter(self)
        area = QRectF(self.rect())
        painter.fillRect(area, QColor('#FFFFFF'))
        painter.setPen(QColor('#DAE4EF'))
        painter.drawRoundedRect(area.adjusted(.5, .5, -.5, -.5), 10, 10)
        if not self._matrix:
            painter.setPen(QColor('#64758B'))
            painter.drawText(area.adjusted(10, 10, -10, -10),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             self._empty_message)
            return
        size = len(self._matrix)
        border = 4
        total = size + border * 2
        cell = min(area.width(), area.height()) / total
        ox = (area.width() - total * cell) / 2
        oy = (area.height() - total * cell) / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#062B55'))
        for r, row in enumerate(self._matrix):
            for c, bit in enumerate(row):
                if bit:
                    painter.drawRect(QRectF(ox + (c + border) * cell, oy + (r + border) * cell, cell + .15, cell + .15))
