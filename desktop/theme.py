"""Zarządzanie motywem kolorystycznym (jasnym i ciemnym) aplikacji desktopowej Rekrutacja PK.

Definiuje ciemny arkusz stylów QSS, paletę Qt oraz funkcje pomocnicze rozjaśniające barwy tekstu
i przyciemniające akcenty wydziałów tak, aby zachować wysoki kontrast i czytelność w obu trybach.
Jest używany przez desktop/app.py przy logowaniu i zmianie motywu oraz przez większość widżetów.
"""
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget


DARK_PAGE = '#101927'
DARK_CARD = '#192638'
DARK_PANEL = '#202F42'
DARK_FIELD = '#111E2E'
DARK_BORDER = '#40536B'
DARK_INK = '#E7EDF6'
DARK_MUTED = '#AABDD3'
DARK_SIDEBAR = '#0D2138'

DARK_STYLE = f'''
QWidget {{ color: {DARK_INK}; }}
QMainWindow, QWidget#root, QDialog {{ background: {DARK_PAGE}; }}
QFrame#sidebar, QWidget#navigation-menu, QWidget#navigation-viewport,
QScrollArea#navigation-scroll {{ background: {DARK_SIDEBAR}; }}
QScrollArea#navigation-scroll QScrollBar:vertical {{ background: {DARK_SIDEBAR}; width: 5px; }}
QFrame#card {{ background: {DARK_CARD}; border-color: #33465D; }}
QFrame#topbar {{ background: {DARK_CARD}; border-bottom-color: #33465D; }}
QFrame#cmsBar, QFrame#cmsShortcut, QFrame#dormRow, QFrame#tuitionPanel, QFrame#slideTile,
QFrame#assetTile, QFrame#tagPill {{ background: {DARK_PANEL}; border-color: {DARK_BORDER}; }}
QFrame#cmsBar[editing="true"] {{ background: #233D59; border-color: #476B94; }}
QFrame#assetTile[activeAsset="true"] {{ border-color: #80AFDD; }}
QLabel#muted {{ color: {DARK_MUTED}; }}
QPushButton {{ background: #275C94; color: #F7FAFF; border-color: #547DB0; }}
QPushButton:hover {{ background: #326DA8; border-color: #729AC8; }}
QPushButton:pressed {{ background: #244F80; }}
QPushButton[secondary="true"] {{ background: {DARK_PANEL}; color: #C8E1FF; border-color: {DARK_BORDER}; }}
QPushButton[secondary="true"]:hover {{ background: #29415D; border-color: #6386B0; }}
QPushButton[danger="true"] {{ background: #3D2632; color: #FFBBC3; border-color: #81515F; }}
QPushButton[danger="true"]:hover {{ background: #522D3B; border-color: #A26075; }}
QPushButton:disabled, QPushButton[secondary="true"]:disabled, QPushButton[danger="true"]:disabled {{
    background: #263345; color: #A0AEC0; border-color: #3B4D64;
}}
QPushButton[nav="true"] {{ background: transparent; color: #C3D3E5; }}
QPushButton[nav="true"]:hover {{ background: #1D3A59; color: #F3F8FF; }}
QPushButton[active="true"], QPushButton[active="true"]:hover {{ background: #294A70; color: #F7FAFF; }}
QPushButton:focus, QPushButton[nav="true"]:focus, QPushButton[secondary="true"]:focus {{
    border: 2px solid #E5B54E;
}}
QMenu {{ background: {DARK_PANEL}; border-color: {DARK_BORDER}; }}
QMenu::item {{ color: {DARK_INK}; }}
QMenu::item:selected {{ background: #29496A; color: #F7FAFF; }}
QMenu::item:disabled {{ color: {DARK_MUTED}; }}
QMenu::separator {{ background: {DARK_BORDER}; }}
QTabBar::tab {{ background: {DARK_PANEL}; color: {DARK_MUTED}; border-color: {DARK_BORDER}; }}
QTabBar::tab:selected {{ background: #26598D; color: #F7FAFF; border-color: #6692BF; }}
QTabBar::tab:hover:!selected {{ background: #29415D; color: #E8F3FF; }}
QTabBar::tab:focus {{ border-color: #E5B54E; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit, QDateTimeEdit {{
    background: {DARK_FIELD}; color: {DARK_INK}; border-color: {DARK_BORDER};
    selection-background-color: #335F8E; selection-color: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus,
QPlainTextEdit:focus, QDateTimeEdit:focus {{ border-color: #78A8DE; }}
QLineEdit:disabled, QDateTimeEdit:disabled, QComboBox:disabled {{
    background: #263345; color: #A0AEC0;
}}
QCalendarWidget QWidget {{ alternate-background-color: {DARK_PANEL}; }}
QCalendarWidget QToolButton {{ color: {DARK_INK}; }}
QCalendarWidget QToolButton:hover {{ background: #29415D; }}
QCalendarWidget QAbstractItemView:enabled, QComboBox QAbstractItemView {{
    color: {DARK_INK}; background: {DARK_CARD}; border-color: {DARK_BORDER};
    selection-background-color: #335F8E; selection-color: #FFFFFF;
}}
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover {{
    background: #335F8E; color: #FFFFFF;
}}
QScrollBar:vertical, QScrollBar:horizontal {{ background: {DARK_PAGE}; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: #536B88; border-radius: 4px; }}
QTableWidget, QListWidget {{
    background: {DARK_CARD}; color: {DARK_INK}; border-color: {DARK_BORDER};
    gridline-color: #33465D; selection-background-color: #294A70; selection-color: #FFFFFF;
    alternate-background-color: #1D2B3E;
}}
QHeaderView::section {{ background: {DARK_PANEL}; color: {DARK_MUTED}; border-bottom-color: {DARK_BORDER}; }}
QCheckBox::indicator {{ background: {DARK_FIELD}; border-color: #829DBA; }}
QCheckBox::indicator:checked {{ background: #278575; border-color: #96CCBE; }}
QCheckBox::indicator:focus {{ border-color: #E5B54E; }}
QToolTip {{ background: #29415D; color: #F2F7FC; border: 1px solid #547395; }}
'''


def dark_mode():
    """Sprawdza, czy aplikacja działa aktualnie w trybie ciemnym wybranym na koncie użytkownika."""
    app = QApplication.instance()
    return app is not None and app.property('accountTheme') == 'dark'


def theme_value(light, dark):
    """Zwraca wariant wartości (np. koloru lub stylu) odpowiedni dla aktywnego motywu aplikacji."""
    return dark if dark_mode() else light


def dark_text(color):
    """Rozjaśnia barwy tekstu, zachowując odcień wydziału lub statusu."""
    if color == '#1D2D46':
        return DARK_INK
    if color == '#55667C':
        return DARK_MUTED
    source = QColor(color)
    if not source.isValid():
        return DARK_INK
    hue, saturation, lightness, opacity = source.getHslF()
    return QColor.fromHslF(hue, min(saturation, .88), max(lightness, .73), opacity).name()


def dark_tint(color, strength=.18):
    """Nadaje ciemnemu tłu odcień akcentu bez zamiany koloru wydziału."""
    source, base = QColor(color), QColor(DARK_CARD)
    return QColor.fromRgbF(
        base.redF() + (source.redF() - base.redF()) * strength,
        base.greenF() + (source.greenF() - base.greenF()) * strength,
        base.blueF() + (source.blueF() - base.blueF()) * strength,
    ).name()


def set_themed_style(widget, light, dark):
    """Zapamiętuje w widżecie oba warianty arkusza QSS i od razu nakłada ten zgodny z bieżącym motywem."""
    widget.setProperty('lightStyle', light)
    widget.setProperty('darkStyle', dark)
    widget.setStyleSheet(theme_value(light, dark))


def dark_palette(light_palette):
    """Tworzy ciemną paletę QPalette dla natywnych kontrolek Qt (linki, zaznaczenia, podpowiedzi)."""
    palette = QPalette(light_palette)
    roles = QPalette.ColorRole
    for role, value in {
        roles.Window: DARK_PAGE, roles.WindowText: DARK_INK, roles.Base: DARK_FIELD,
        roles.AlternateBase: DARK_PANEL, roles.Text: DARK_INK, roles.Button: DARK_PANEL,
        roles.ButtonText: DARK_INK, roles.PlaceholderText: DARK_MUTED, roles.Mid: DARK_BORDER,
        roles.Highlight: '#335F8E', roles.HighlightedText: '#FFFFFF', roles.Link: '#A8D4FF',
        roles.LinkVisited: '#D6B9FF', roles.ToolTipBase: DARK_PANEL, roles.ToolTipText: DARK_INK,
    }.items():
        palette.setColor(role, QColor(value))
    for role in (roles.Text, roles.WindowText, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor('#A0AEC0'))
    return palette


def apply_window_theme(window, theme, base_style, light_palette):
    """Przełącza motyw całego okna głównego i aktualizuje indywidualne style wszystkich podrzędnych widżetów."""
    app = QApplication.instance()
    app.setProperty('accountTheme', theme)
    app.setPalette(dark_palette(light_palette) if theme == 'dark' else light_palette)
    window.setStyleSheet(base_style + (DARK_STYLE if theme == 'dark' else ''))
    # Odświeżamy także kontrolki mające własne pary stylów zapisane przez set_themed_style().
    property_name = 'darkStyle' if theme == 'dark' else 'lightStyle'
    for widget in window.findChildren(QWidget):
        style = widget.property(property_name)
        if style is not None:
            widget.setStyleSheet(style)
        widget.update()
