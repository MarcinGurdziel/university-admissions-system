"""Offline'owy renderer kodów QR dla Qt wykorzystujący czysto pythonową bibliotekę segno."""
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
        self._text = (text or '').strip()
        self._matrix = []
        if self._text:
            try:
                import segno
                qr = segno.make(self._text, error='m')
                self._matrix = [list(row) for row in qr.matrix]
            except Exception:
                self._matrix = []
        self.setAccessibleName(f'Kod QR: {self._text}' if self._text else 'Kod QR')
        self.setToolTip(self._text)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        area = QRectF(self.rect())
        painter.fillRect(area, QColor('#FFFFFF'))
        painter.setPen(QColor('#DAE4EF'))
        painter.drawRoundedRect(area.adjusted(.5, .5, -.5, -.5), 10, 10)
        if not self._matrix:
            painter.setPen(QColor('#64758B'))
            painter.drawText(area.adjusted(10, 10, -10, -10),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             'Kod QR dostępny po uruchomieniu adresu' if not self._text else 'Zainstaluj pakiet segno, aby wyświetlić QR')
            return
        size = len(self._matrix)
        border = 2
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
