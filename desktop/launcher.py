"""Okna startowe aplikacji desktopowej: wybór trybu uruchomienia i łączenie z serwerem zespołu.

Zanim otworzy się główny panel administratora (app.py), ten plik pyta użytkownika, czy chce
pracować lokalnie, uruchomić serwer dla zespołu, czy połączyć się z istniejącym serwerem
w sieci lokalnej (LAN + kod parowania) albo przez publiczny adres HTTPS (np. Cloudflare Tunnel).
Wykorzystuje warstwę sieciową z modułu networking oraz asynchroniczne zadania z desktop/client.py.
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
from .client import asynchronously
from .widgets import box, label, button, combo, field, MUTED
from .visuals import FacultyRibbon
from networking import (connect_server, discover_team_servers, parse_server_target,
                        reconnect_team_server, saved_public_server_url)


class TeamConnectionDialog(QDialog):
    """Okno wyszukiwania serwerów w sieci LAN (z parowaniem kodem) oraz łączenia przez publiczny link HTTPS."""

    def __init__(self, parent):
        super().__init__(parent)
        self.profile = None
        self.busy = False
        self.setWindowTitle('Połącz z serwerem Rekrutacji PK')
        if not QApplication.windowIcon().isNull():
            self.setWindowIcon(QApplication.windowIcon())
        self.setMinimumWidth(560)
        layout = box(self, margins=26, spacing=12)
        layout.addWidget(label('Połącz z serwerem PK', 24, bold=True))
        layout.addWidget(label(
            'W sieci lokalnej wybierz znaleziony serwer i przy pierwszym połączeniu wpisz kod z panelu serwera. '
            'Przez Internet (tunel Cloudflare / Tailscale) wystarczy sam link https://… bez kodu i bez plików.',
            13, MUTED, wrap=True))
        self.status = label('Wyszukiwanie serwerów PK…', 13, MUTED, wrap=True)
        self.status.setMinimumHeight(44)
        layout.addWidget(self.status)
        row = box(horizontal=True)
        self.servers = combo([])
        self.servers.setAccessibleName('Znaleziony serwer PK')
        row.addWidget(self.servers, 1)
        self.refresh = button('Szukaj ponownie', lambda: self._search(False), secondary=True)
        row.addWidget(self.refresh)
        layout.addLayout(row)
        self.address = field(layout, 'Adres ręczny LAN lub link HTTPS (opcjonalnie)',
                             saved_public_server_url(),
                             placeholder='np. 192.168.1.20:58443 albo https://nazwa.trycloudflare.com')
        self.address.setMaxLength(160)
        self.code = field(layout, 'Kod połączenia (tylko przy pierwszym połączeniu w LAN)',
                          placeholder='XXXX-XXXX-XXXX-XXXX')
        self.code.setMaxLength(40)
        actions = box(horizontal=True)
        actions.addStretch()
        actions.addWidget(button('Wróć', self.reject, secondary=True))
        self.connect = button('Połącz', self._connect)
        actions.addWidget(self.connect)
        layout.addLayout(actions)
        self.address.textChanged.connect(self._update_buttons)
        self.servers.currentIndexChanged.connect(self._update_buttons)
        self._update_buttons()
        QTimer.singleShot(0, self._search)

    def _is_public_address(self):
        raw = self.address.text().strip()
        if not raw:
            return False
        try:
            return parse_server_target(raw)[0] == 'public_https'
        except ValueError:
            return False

    def _update_buttons(self):
        public_tls = self._is_public_address()
        self.code.setEnabled(not self.busy and not public_tls)
        self.code.setPlaceholderText(
            'Nie wymagany — certyfikat HTTPS weryfikowany automatycznie' if public_tls else 'XXXX-XXXX-XXXX-XXXX'
        )
        self.refresh.setEnabled(not self.busy)
        self.connect.setEnabled(not self.busy and bool(self.address.text().strip() or self.servers.currentData()))

    def _start(self, message):
        self.busy = True
        self.status.setText(message)
        self._update_buttons()

    def _search(self, try_saved=True):
        """Asynchronicznie próbuje wznowić zapisane połączenie lub wykrywa serwery w sieci lokalnej."""
        self._start('Sprawdzanie zapamiętanego połączenia i wyszukiwanie serwerów PK…' if try_saved
                    else 'Wyszukiwanie serwerów PK…')

        def find():
            saved = reconnect_team_server() if try_saved else None
            return saved, [] if saved else discover_team_servers()

        asynchronously(find, self._found, self._failed)

    def _found(self, result):
        if not self.isVisible():
            return
        saved, servers = result
        if saved is not None:
            self._connected(saved)
            return
        self.servers.clear()
        for host, port in servers:
            self.servers.addItem(f'PK · {host}:{port}', f'https://{host}:{port}')
        self.status.setText('Wybierz serwer PK lub wklej link HTTPS.' if servers else
                            'Nie znaleziono serwera PK w LAN. Wpisz adres IPv4 albo link HTTPS z panelu serwera.')
        self.busy = False
        self._update_buttons()

    def _connect(self):
        address = self.address.text().strip() or self.servers.currentData()
        if not address:
            return
        try:
            kind, _, _ = parse_server_target(address)
        except ValueError as error:
            self._failed(str(error))
            return
        # Publiczne adresy HTTPS korzystają ze standardowej weryfikacji TLS, więc kod parowania LAN nie jest potrzebny.
        code = '' if kind == 'public_https' else self.code.text()
        self._start('Weryfikacja certyfikatu HTTPS serwera…')
        asynchronously(lambda: connect_server(address, code), self._connected, self._failed)

    def _connected(self, profile):
        if self.isVisible():
            self.profile = profile
            self.accept()

    def _failed(self, message):
        if self.isVisible():
            self.status.setText(message)
            self.busy = False
            self._update_buttons()


def choose_mode():
    """Wyświetla okno startowe wyboru trybu uruchomienia: lokalny, serwer dla zespołu lub klient sieciowy."""
    dialog = QDialog()
    dialog.setWindowTitle('Rekrutacja PK • sposób uruchomienia')
    if not QApplication.windowIcon().isNull():
        dialog.setWindowIcon(QApplication.windowIcon())
    dialog.setMinimumWidth(620)
    layout = box(dialog, margins=30, spacing=16)
    layout.addWidget(label('Jak dziś pracujesz?', 28, bold=True))
    layout.addWidget(FacultyRibbon())
    layout.addWidget(label(
        'Jedna baza PostgreSQL, wspólne zgłoszenia, aplikacja administratora oraz portal webowy w przeglądarce dla kandydatów i komisji.',
        14, MUTED, wrap=True))
    selected = {}
    def pick(mode, profile=None):
        selected.update(mode=mode, profile=profile)
        dialog.accept()
    layout.addWidget(button('Na tym komputerze', lambda: pick('local')))
    layout.addWidget(label('Samodzielna demonstracja. Serwer, baza i lokalny portal webowy uruchomią się automatycznie.', 12, MUTED, wrap=True))
    layout.addWidget(button('Uruchom serwer dla zespołu', lambda: pick('host'), secondary=True))
    layout.addWidget(label('Ten komputer przechowuje bazę i udostępnia portal webowy (LAN / tunel HTTPS) oraz dostęp dla innych komputerów administratora.', 12, MUTED, wrap=True))
    def connect():
        connection = TeamConnectionDialog(dialog)
        if connection.exec():
            pick('client', connection.profile)
    layout.addWidget(button('Połącz z serwerem w sieci', connect, secondary=True))
    layout.addWidget(label(
        'Łączy się w sieci Wi-Fi / LAN (wykrywanie + kod przy pierwszym razie) albo przez publiczny link HTTPS (np. Cloudflare Tunnel / Tailscale) — bez przesyłania plików .json.',
        12, MUTED, wrap=True))
    dialog.exec()
    return selected
