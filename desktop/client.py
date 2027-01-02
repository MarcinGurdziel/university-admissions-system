"""Wielowątkowy klient HTTP/HTTPS do komunikacji aplikacji desktopowej z serwerem Rekrutacja PK.

Odpowiada za bezpieczne przesyłanie żądań JSON i plików (np. zdjęć redakcyjnych czy dokumentów)
oraz wykonywanie długich operacji w tle, tak aby interfejs graficzny pozostał płynny.
Korzysta z niego główne okno (app.py), launcher sieciowy (launcher.py) oraz okna dialogowe CMS.
"""
from http.cookiejar import DefaultCookiePolicy
from pathlib import Path
from threading import Lock, local
import requests
from requests.adapters import HTTPAdapter
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class ApiError(Exception):
    """Wyjątek reprezentujący błąd komunikacji z API lub odrzucenie żądania przez serwer."""
    pass


def message(data):
    """Spłaszcza zagnieżdżoną strukturę błędów JSON (listy i słowniki) do czytelnego komunikatu."""
    if isinstance(data, list):
        return '\n'.join(message(v) for v in data)
    if isinstance(data, dict):
        return '\n'.join(message(v) for v in data.values())
    return str(data)


class Client:
    """Klient API utrzymujący oddzielną sesję requests.Session (Keep-Alive) dla każdego wątku roboczego."""

    def __init__(self, base_url, verify=True):
        self.base_url = base_url
        self.verify = verify
        self.token = ''
        self._local = local()
        self._sessions = []
        self._sessions_lock = Lock()

    def _session(self):
        """Zwraca lub tworzy wątkową sesję HTTP z pulą połączeń Keep-Alive, bez proxy środowiskowych i bez ciasteczek."""
        session = getattr(self._local, 'session', None)
        if session is None:
            session = requests.Session()
            # Wyłączamy systemowe proxy i ciasteczka — API używa wyłącznie jawnego nagłówka Bearer.
            session.trust_env = False
            session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
            session.mount('http://', adapter)
            session.mount('https://', adapter)
            self._local.session = session
            with self._sessions_lock:
                self._sessions.append(session)
        return session

    def close(self):
        """Zamyka wszystkie otwarte sesje HTTP utworzone przez wątki robocze klienta."""
        with self._sessions_lock:
            sessions, self._sessions = self._sessions, []
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass
        if hasattr(self._local, 'session'):
            delattr(self._local, 'session')

    def request(self, path, data=None, file=None, binary=False):
        """Wykonuje żądanie GET/POST z uwierzytelnianiem Bearer i mapuje błędy TLS/sieci na ApiError."""
        token = self.token
        headers = {'Authorization': 'Bearer ' + token} if token else {}
        session = self._session()
        try:
            kwargs = {'headers': headers, 'timeout': (4, 40), 'verify': self.verify, 'allow_redirects': False}
            if file:
                with Path(file).open('rb') as source:
                    response = session.post(
                        self.base_url + path, data=data,
                        files={'file': (Path(file).name, source)}, **kwargs,
                    )
            elif data is not None:
                response = session.post(self.base_url + path, json=data, **kwargs)
            else:
                response = session.get(self.base_url + path, **kwargs)
        except requests.exceptions.SSLError:
            raise ApiError('Nie udało się potwierdzić tożsamości serwera. Sprawdź datę komputera i połącz się ponownie z właściwym serwerem.')
        except requests.RequestException:
            raise ApiError('Brak połączenia z serwerem. Sprawdź sieć i czy laptop serwera nadal działa. Zapisane dane pozostają na serwerze; odśwież widok przed ponowieniem operacji.')
        if not 200 <= response.status_code < 300:
            # Jeśli serwer odrzucił token (401), unieważniamy go tylko wtedy, gdy w międzyczasie nie zalogowano nowej sesji.
            if response.status_code == 401 and self.token == token:
                self.token = ''
            try:
                detail = message(response.json())
            except ValueError:
                detail = 'Serwer nie mógł wykonać operacji. Jeśli problem się powtarza, zgłoś go administratorowi.'
            raise ApiError(detail)
        return response.content if binary else response.json()


class TaskSignals(QObject):
    """Sygnały Qt bezpiecznie przekazujące wynik lub błąd z wątku roboczego do wątku UI."""
    done = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    """Zadanie QRunnable wykonujące synchroniczną funkcję w globalnej puli wątków Qt."""

    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = TaskSignals()

    def run(self):
        """Wykonuje przekazaną funkcję w wątku roboczym i odsyła wynik lub treść wyjątku sygnałem Qt."""
        try:
            self.signals.done.emit(self.function())
        except Exception as error:
            self.signals.failed.emit(str(error))


def asynchronously(function, done, failed):
    """Uruchamia funkcję w globalnym QThreadPool i podpina callbacki sukcesu oraz błędu."""
    task = Task(function)
    task.signals.done.connect(done)
    task.signals.failed.connect(failed)
    QThreadPool.globalInstance().start(task)
    return task
