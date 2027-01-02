"""Nakładka płynnego przejścia wizualnego podczas przełączania zakładek w głównym oknie aplikacji.

Przechwytuje zrzut starej i nowej podstrony, a następnie płynnie odsłania nowy widok,
eliminując migotanie podczas przebudowy układu. Współpracuje z metodą navigate() w desktop/app.py
i respektuje motyw jasny/ciemny z desktop/theme.py.
"""
from math import ceil

from PySide6.QtCore import QCoreApplication, QEasingCurve, QEvent, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from .widgets import PAGE_BACKGROUND
from .theme import DARK_PAGE, theme_value


class PageTransition(QWidget):
    """Odsłania nowo wyrenderowaną stronę na nieprzezroczystej warstwie ponad stosem widoków."""

    def __init__(self, stack):
        super().__init__(stack)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.outgoing = self.incoming = None
        self.progress = 0.
        self.animation = QVariantAnimation(self, duration=160, easingCurve=QEasingCurve.Type.InOutCubic)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.valueChanged.connect(self.set_progress)
        self.animation.finished.connect(self.finish)
        stack.installEventFilter(self)
        self.hide()

    @staticmethod
    def capture(widget):
        """Wykonuje ostro przeskalowany (HiDPI) zrzut ekranowy podanego widżetu do pamięci podręcznej."""
        scale = widget.devicePixelRatioF()
        frame = QPixmap(ceil(widget.width() * scale), ceil(widget.height() * scale))
        frame.setDevicePixelRatio(scale)
        frame.fill(QColor(theme_value(PAGE_BACKGROUND, DARK_PAGE)))
        widget.render(frame)
        return frame

    def cover(self, previous):
        """Przykrywa stos stron zrzutem poprzedniego widoku tuż przed podmianą zawartości."""
        self.outgoing = self.capture(self if self.isVisible() else previous)
        self.animation.stop()
        self.incoming = None
        self.progress = 0.
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.update()

    def reveal(self, page):
        """Przechwytuje nowo zbudowaną podstronę i uruchamia krótką animację jej odsłaniania."""
        # Obszar przewijania może mieć jeszcze zakolejkowane przeliczenia układu po wyświetleniu strony.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.incoming = self.capture(page)
        self.animation.start()

    def set_progress(self, value):
        """Aktualizuje postęp odsłaniania nowej strony (0.0–1.0) i odświeża nakładkę."""
        self.progress = value
        self.update()

    def finish(self):
        """Natychmiast kończy animację, ukrywa nakładkę i zwalnia buforowane zrzuty stron."""
        self.animation.stop()
        self.hide()
        self.outgoing = self.incoming = None

    def eventFilter(self, watched, event):
        """Dopasowuje rozmiar nakładki, gdy użytkownik zmieni wymiary okna w trakcie przejścia."""
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        """Rysuje starą stronę w tle oraz stopniowo odsłaniany fragment nowej strony."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        painter.fillRect(area, QColor(theme_value(PAGE_BACKGROUND, DARK_PAGE)))
        if self.outgoing is not None:
            painter.drawPixmap(area, self.outgoing, QRectF(self.outgoing.rect()))
        if self.incoming is not None:
            reveal = QRectF(area)
            reveal.setWidth(area.width() * self.progress)
            painter.setClipRect(reveal)
            painter.drawPixmap(area, self.incoming, QRectF(self.incoming.rect()))
