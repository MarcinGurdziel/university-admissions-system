"""Moduł sieciowy dla pracy zespołowej w sieci LAN oraz bezpiecznego udostępniania zdalnego.

Odpowiada za automatyczne wykrywanie serwera Rekrutacji PK w sieci lokalnej, generowanie
prywatnego urzędu certyfikacji (CA) i certyfikatów HTTPS, parowanie stanowisk za pomocą
16-znakowego kodu lub pliku połączenia oraz uruchamianie publicznego tunelu Cloudflare.
Łączy się z oknem uruchamiania w `start.py`, modułem `portable.py` oraz panelem desktopowym.
"""
from base64 import b32encode
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hmac
from http.client import HTTPSConnection, HTTPException
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
from tempfile import NamedTemporaryFile
from threading import Event, Thread
from time import monotonic
from urllib.parse import urlsplit
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from admissions.version import INSTITUTION_ID
from portable import DATA, HIDDEN, HOME


TEAM_PORT = 58443
DISCOVERY_PORT = int(os.environ.get('PK_DISCOVERY_PORT', 58444))
DISCOVERY_PREFIX = f'rekrutacja-lan/1 {INSTITUTION_ID} '.encode('ascii')
DISCOVERY_LENGTH = len(DISCOVERY_PREFIX) + 16 + 6


def _primary_ipv4():
    """Zwraca główny wychodzący adres IPv4 hosta z tablicy routingu systemu (bez wysyłania pakietów)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('192.0.2.1', 80))
            ip = ipaddress.IPv4Address(sock.getsockname()[0])
            if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast):
                return str(ip)
    except OSError:
        pass
    return ''


def addresses():
    """Zwraca posortowaną listę nazw hosta i adresów IP bieżącego komputera używanych w certyfikacie TLS."""
    names = {'localhost', '127.0.0.1', socket.gethostname()}
    primary = _primary_ipv4()
    if primary:
        names.add(primary)
    try:
        names.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return sorted(names)


def _lan_ip_sort_key(ip_str, primary=''):
    """Klucz rankingu adresów LAN preferujący główny interfejs oraz sieci 192.168/10 nad mostki wirtualne."""
    ip = ipaddress.IPv4Address(ip_str)
    octets = ip.packed
    if primary and ip_str == primary:
        return (0,)
    # Przesuwa typowe bramy mostków WSL2 / Hyper-V / Docker (172.16-31.x.1) za rzeczywiste interfejsy Wi-Fi/LAN.
    if octets[0] == 172 and 16 <= octets[1] <= 31 and octets[3] == 1:
        return (4,)
    if octets[0] == 192 and octets[1] == 168:
        return (1,)
    if octets[0] == 10:
        return (2,)
    return (3,)


def lan_ipv4_addresses(hosts=None):
    """Zwraca posortowaną według priorytetu listę użytecznych adresów IPv4 hosta w sieci LAN."""
    primary = _primary_ipv4()
    found = []
    for item in (hosts if hosts is not None else addresses()):
        try:
            ip = ipaddress.IPv4Address(item)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            continue
        found.append(str(ip))
    return sorted(dict.fromkeys(found), key=lambda addr: _lan_ip_sort_key(addr, primary))


def prepare_tls(hosts=None):
    """Generuje lub wczytuje prywatny urząd certyfikacji (CA) i wystawia certyfikat serwera TLS z listą SAN."""
    hosts = sorted(set(hosts or addresses()))
    folder = DATA / 'tls'
    folder.mkdir(parents=True, exist_ok=True)
    ca_key_path, ca_path = folder / 'ca-key.pem', folder / 'ca.pem'
    now = datetime.now(timezone.utc)
    if ca_path.exists():
        ca = x509.load_pem_x509_certificate(ca_path.read_bytes())
        key = serialization.load_pem_private_key(ca_key_path.read_bytes(), None)
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        ca = None
    if ca is None or not any(isinstance(e.value, x509.SubjectKeyIdentifier) for e in ca.extensions):
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Rekrutacja PK — prywatny serwer projektu')])
        ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
              .not_valid_after(now + timedelta(days=3650))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
              .sign(key, hashes.SHA256()))
        ca_key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        if os.name != 'nt':
            os.chmod(ca_key_path, 0o600)
        ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sans = []
    for host in hosts:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            sans.append(x509.DNSName(host))
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, socket.gethostname())]))
            .issuer_name(ca.subject).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False)
            .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), True)
            .add_extension(x509.SubjectAlternativeName(sans), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(key, hashes.SHA256()))
    (folder / 'server.pem').write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + ca_path.read_bytes())
    server_key_path = folder / 'server-key.pem'
    server_key_path.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    if os.name != 'nt':
        os.chmod(server_key_path, 0o600)
    return folder


def connection_profile(host, port):
    """Buduje słownik profilu połączenia HTTPS zawierający adres serwera, certyfikat CA i jego odcisk SHA-256."""
    pem = (DATA / 'tls/ca.pem').read_text('ascii')
    cert = x509.load_pem_x509_certificate(pem.encode('ascii'))
    return {'format': 'rekrutacja-pk-connection-v1', 'url': f'https://{host}:{int(port)}',
            'server_name': socket.gethostname(), 'ca_pem': pem,
            'fingerprint': cert.fingerprint(hashes.SHA256()).hex()}


def import_profile(path):
    """Wczytuje, weryfikuje i zapisuje plik profilu połączenia otrzymany od administratora serwera."""
    value, cert = read_profile(path)
    return save_profile(value, cert)


def read_profile(path):
    """Odczytuje plik profilu połączenia HTTPS i sprawdza zgodność adresu, portu oraz odcisku certyfikatu CA."""
    path = Path(path)
    if path.stat().st_size > 65536:
        raise ValueError('Plik połączenia jest zbyt duży.')
    value = json.loads(path.read_text('utf-8-sig'))
    if not isinstance(value, dict) or not all(isinstance(value.get(k), str) for k in ('url', 'ca_pem', 'fingerprint')):
        raise ValueError('Plik połączenia ma niekompletne dane.')
    url = urlsplit(value['url'])
    if (value.get('format') != 'rekrutacja-pk-connection-v1' or url.scheme != 'https' or not url.hostname
            or url.username or url.password or url.path not in ['', '/'] or url.query or url.fragment):
        raise ValueError('Niepoprawny plik połączenia HTTPS.')
    # Weryfikacja numeru portu i zaufanie wyłącznie publicznemu certyfikatowi CA przekazanemu przez hosta.
    port = url.port if url.port is not None else 443
    if not 1 <= port <= 65535:
        raise ValueError('Niepoprawny port serwera.')
    cert = x509.load_pem_x509_certificate(value['ca_pem'].encode('ascii'))
    constraints = next((ext.value for ext in cert.extensions if isinstance(ext.value, x509.BasicConstraints)), None)
    if constraints is None or not constraints.ca:
        raise ValueError('Plik nie zawiera certyfikatu urzędu serwera.')
    fingerprint = cert.fingerprint(hashes.SHA256()).hex()
    if value.get('fingerprint') != fingerprint:
        raise ValueError('Odcisk certyfikatu nie zgadza się z plikiem połączenia.')
    value = {'format': value['format'], 'url': value['url'].rstrip('/'), 'ca_pem': value['ca_pem'],
             'fingerprint': fingerprint, 'institution': value.get('institution')}
    return value, cert


def save_profile(value, cert):
    """Zapisuje zweryfikowany profil połączenia i zaufany certyfikat CA w katalogu lokalnym klienta."""
    folder = DATA / 'client'
    folder.mkdir(parents=True, exist_ok=True)
    trust = folder / (value['fingerprint'] + '.pem')
    for path, content in ((trust, cert.public_bytes(serialization.Encoding.PEM)),
                          (folder / 'connection.json', json.dumps(value, indent=2).encode('utf-8'))):
        with NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False) as stream:
            pending = Path(stream.name)
            stream.write(content)
        try:
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    return value['url'] + '/api', str(trust), value


@contextmanager
def advertise_team_server(bind, api_port):
    """Rozgłasza w tle port serwera HTTPS na zapytania broadcast UDP w sieci LAN."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        try:
            listener.bind((bind, DISCOVERY_PORT))
        except OSError as error:
            logging.warning('Wykrywanie serwera jest niedostępne. Dostęp przez adres HTTPS działa dalej: %s', error)
            yield
            return
        listener.settimeout(.25)
        stop = Event()
        advertised_port = f'{api_port:05d}'.encode('ascii')

        def respond():
            """Odsyła aktualny port HTTPS serwera w odpowiedzi na poprawne zapytania broadcast UDP."""
            while not stop.is_set():
                try:
                    packet, peer = listener.recvfrom(65535)
                    # Odpowiedź nie jest dłuższa niż zapytanie i zawiera wyłącznie publiczny numer portu.
                    if (len(packet) == DISCOVERY_LENGTH and packet.startswith(DISCOVERY_PREFIX)
                            and packet.endswith(b' 00000')):
                        listener.sendto(packet[:-5] + advertised_port, peer)
                except TimeoutError:
                    pass
                except OSError:
                    if not stop.is_set():
                        logging.warning('Przerwano wykrywanie serwera. Dostęp przez adres HTTPS pozostaje dostępny.')
                    return

        thread = Thread(target=respond, name='lan-discovery', daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()


def discover_team_servers(target='255.255.255.255', timeout=1.2):
    """Wyszukuje działające w sieci lokalnej serwery Rekrutacji PK przez rozgłoszenie UDP."""
    probe = DISCOVERY_PREFIX + secrets.token_hex(8).encode('ascii') + b' '
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        client.sendto(probe + b'00000', (target, DISCOVERY_PORT))
        deadline = monotonic() + timeout
        while (remaining := deadline - monotonic()) > 0:
            client.settimeout(remaining)
            try:
                reply, peer = client.recvfrom(65535)
            except TimeoutError:
                break
            if (peer[1] == DISCOVERY_PORT and len(reply) == DISCOVERY_LENGTH
                    and reply.startswith(probe) and reply[-5:].isdigit()):
                port = int(reply[-5:])
                if 1 <= port <= 65535:
                    found.add((peer[0], port))
    return sorted(found)


def _certificate_code(cert):
    return b32encode(cert.fingerprint(hashes.SHA256())[:10]).decode('ascii')


def team_pairing_code():
    """Zwraca czytelny, 16-znakowy kod parowania wyliczony z odcisku certyfikatu CA serwera."""
    code = _certificate_code(x509.load_pem_x509_certificate((DATA / 'tls/ca.pem').read_bytes()))
    return '-'.join(code[i:i + 4] for i in range(0, len(code), 4))


def parse_team_address(value):
    """Waliduje i rozbija wpisany przez użytkownika adres IPv4 serwera zespołu na host i numer portu."""
    value = value.strip()
    try:
        parsed = urlsplit(value if value.startswith('https://') else 'https://' + value)
        if parsed.username or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError
        host = ipaddress.IPv4Address(parsed.hostname)
        port = TEAM_PORT if parsed.port is None else parsed.port
        if host.is_unspecified or host.is_multicast or int(host) == 0xffffffff or not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError('Wpisz adres IPv4 serwera, np. 192.168.1.20 lub 192.168.1.20:58443.') from None
    return str(host), port


_HOSTNAME_RE = re.compile(r'^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$')


def parse_server_target(value):
    """Parsuje adres IPv4 w sieci LAN lub publiczną domenę HTTPS (np. Cloudflare Tunnel / Tailscale)."""
    raw = (value or '').strip()
    if not raw:
        raise ValueError('Wpisz adres serwera w sieci LAN lub link HTTPS (np. z tunelu).')
    if raw.lower().startswith('http://'):
        raise ValueError('Połączenie wymaga protokołu HTTPS. Użyj adresu https://… albo adresu IPv4 w sieci LAN.')
    try:
        host, port = parse_team_address(raw)
        return 'lan', host, port
    except ValueError:
        pass
    try:
        parsed = urlsplit(raw if raw.lower().startswith('https://') else 'https://' + raw)
        if (parsed.scheme.lower() != 'https' or parsed.username or parsed.password
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment or not parsed.hostname):
            raise ValueError
        hostname = parsed.hostname.lower().rstrip('.')
        port = 443 if parsed.port is None else parsed.port
        if not _HOSTNAME_RE.match(hostname) or not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError('Wpisz adres IPv4 w sieci LAN (np. 192.168.1.20:58443) lub adres HTTPS (np. https://nazwa.trycloudflare.com).') from None
    return 'public_https', hostname, port


def validate_public_url(value):
    """Sprawdza, czy podany tekst jest poprawnym publicznym adresem HTTPS z nazwą domeny."""
    kind, host, port = parse_server_target(value)
    if kind != 'public_https':
        raise ValueError('Podaj publiczny adres HTTPS z nazwą domeny (np. https://nazwa.ts.net).')
    return f'https://{host}' if port == 443 else f'https://{host}:{port}'


def _verify_public_server(host, port):
    context = ssl.create_default_context()
    connection = HTTPSConnection(host, port, context=context, timeout=6)
    try:
        connection.request('GET', '/api/health')
        with connection.getresponse() as response:
            result = json.loads(response.read(4096)) if response.status == 200 else {}
    finally:
        connection.close()
    if not isinstance(result, dict) or result.get('institution') != INSTITUTION_ID:
        raise ValueError('Ten serwer nie należy do tej uczelni lub wymaga aktualizacji.')
    if not result.get('ready'):
        raise ValueError('Serwer nadal przygotowuje dane. Spróbuj ponownie za chwilę.')


def _public_server_file():
    return DATA / 'client' / 'public_server.txt'


def saved_public_server_url():
    """Zwraca ostatnio zapisany publiczny adres HTTPS serwera (lub pusty napis, jeśli brak)."""
    path = _public_server_file()
    try:
        raw = path.read_text('utf-8').strip()
        return validate_public_url(raw) if raw else ''
    except (OSError, ValueError):
        return ''


def connect_public_server(host, port=443):
    """Łączy się z serwerem udostępnionym przez zaufany publiczny HTTPS (Cloudflare Tunnel, Tailscale Funnel, VPS)."""
    try:
        _verify_public_server(host, port)
    except ssl.SSLError:
        raise ValueError('Certyfikat HTTPS tego adresu nie został zweryfikowany przez zaufany urząd certyfikacji.') from None
    except (OSError, HTTPException):
        raise ValueError('Brak odpowiedzi z podanego adresu HTTPS. Sprawdź link, połączenie z Internetem i czy serwer działa.') from None
    base_url = f'https://{host}' if port == 443 else f'https://{host}:{port}'
    folder = DATA / 'client'
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False) as stream:
        pending = Path(stream.name)
        stream.write((base_url + '\n').encode('utf-8'))
    try:
        pending.replace(_public_server_file())
    finally:
        pending.unlink(missing_ok=True)
    profile = {'url': base_url, 'institution': INSTITUTION_ID, 'public_tls': True}
    return base_url + '/api', True, profile


def connect_server(raw_address, pairing_code=''):
    """Łączy z serwerem LAN IPv4 (parowanie prywatnym CA) albo z publicznym adresem HTTPS (systemowy magazyn TLS)."""
    kind, host, port = parse_server_target(raw_address)
    if kind == 'public_https':
        return connect_public_server(host, port)
    return connect_team_server(host, port, pairing_code)


def _public_ca(host, port):
    """Pobiera certyfikat CA z łańcucha TLS serwera na potrzeby weryfikacji kodem parowania."""
    if not hasattr(ssl.SSLSocket, 'get_unverified_chain'):
        raise ValueError('Parowanie kodem wymaga Pythona 3.13. Możesz użyć pakietu Windows lub importu pliku.')
    # Ten uścisk dłoni służy wyłącznie pobraniu łańcucha certyfikatów; żądania aplikacji używają zweryfikowanego kontekstu.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=3) as raw:
        with context.wrap_socket(raw, server_hostname=host) as connection:
            chain = connection.get_unverified_chain()
    if len(chain) < 2:
        raise ValueError('Serwer nie udostępnia certyfikatu do parowania. Uruchom aktualny serwer dla zespołu.')
    return x509.load_der_x509_certificate(chain[-1])


def _verify_team_server(host, port, cert):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=cert.public_bytes(serialization.Encoding.PEM).decode('ascii'))
    connection = HTTPSConnection(host, port, context=context, timeout=3)
    try:
        connection.request('GET', '/api/health')
        with connection.getresponse() as response:
            result = json.loads(response.read(4096)) if response.status == 200 else {}
    finally:
        connection.close()
    if not isinstance(result, dict) or result.get('institution') != INSTITUTION_ID:
        raise ValueError('Ten serwer nie należy do tej uczelni lub wymaga aktualizacji.')
    if not result.get('ready'):
        raise ValueError('Serwer nadal przygotowuje dane. Spróbuj ponownie za chwilę.')


def connect_team_server(host, port, pairing_code=''):
    """Paruje klienta z serwerem zespołu za pomocą 16-znakowego kodu odcisku CA lub zapisanego profilu."""
    code = ''.join(pairing_code.upper().replace('-', '').split())
    try:
        if code:
            if len(code) != 16 or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567' for c in code):
                raise ValueError('Wpisz 16 znaków kodu widocznego w panelu serwera.')
            cert = _public_ca(host, port)
            if not hmac.compare_digest(code, _certificate_code(cert)):
                raise ValueError('Kod nie pasuje do tego serwera. Sprawdź adres i kod na laptopie serwera.')
        else:
            try:
                saved, cert = read_profile(DATA / 'client/connection.json')
                if saved['institution'] != INSTITUTION_ID:
                    raise ValueError
            except (OSError, ValueError):
                raise ValueError('Przy pierwszym połączeniu wpisz kod z panelu serwera.') from None
        _verify_team_server(host, port, cert)
    except ssl.SSLError:
        raise ValueError('Nie udało się potwierdzić certyfikatu. Sprawdź adres, kod i datę obu komputerów.') from None
    except (OSError, HTTPException):
        raise ValueError('Brak odpowiedzi. Sprawdź adres, wspólną sieć i czy serwer dla zespołu działa.') from None
    value = {'format': 'rekrutacja-pk-connection-v1', 'url': f'https://{host}:{port}',
             'ca_pem': cert.public_bytes(serialization.Encoding.PEM).decode('ascii'),
             'fingerprint': cert.fingerprint(hashes.SHA256()).hex(), 'institution': INSTITUTION_ID}
    return save_profile(value, cert)


def reconnect_team_server():
    """Próbuje automatycznie odnowić połączenie z ostatnio używanym serwerem LAN lub publicznym HTTPS."""
    try:
        value, _ = read_profile(DATA / 'client/connection.json')
        if value['institution'] == INSTITUTION_ID:
            return connect_team_server(*parse_team_address(value['url']))
    except (OSError, ValueError):
        pass
    saved_public = saved_public_server_url()
    if saved_public:
        try:
            _, host, port = parse_server_target(saved_public)
            return connect_public_server(host, port)
        except ValueError:
            pass
    return None


_TRYCLOUDFLARE_RE = re.compile(r'https://(?!api\.)[a-z0-9][a-z0-9-]+\.trycloudflare\.com')


def find_cloudflared():
    """Wyszukuje plik wykonywalny `cloudflared` w katalogu `vendor/cloudflared` lub w systemowym PATH."""
    for candidate in (HOME / 'vendor' / 'cloudflared' / 'cloudflared.exe',
                      HOME / 'vendor' / 'cloudflared' / 'cloudflared'):
        if candidate.is_file():
            return str(candidate)
    return shutil.which('cloudflared')


def _doh_record_ready(hostname, timeout=3.5):
    """Sprawdza przez Cloudflare DoH propagację rekordu DNS tunelu bez zatruwania negatywnego cache DNS systemu."""
    import requests
    try:
        resp = requests.get(
            'https://cloudflare-dns.com/dns-query',
            params={'name': hostname, 'type': 'A'},
            headers={'Accept': 'application/dns-json'},
            timeout=timeout,
        )
        if resp.status_code == 200:
            payload = resp.json()
            return payload.get('Status') == 0 and bool(payload.get('Answer'))
    except Exception:
        pass
    return False


class CloudflareTunnel:
    """Bezkonfiguracyjny publiczny tunel HTTPS kierujący ruch wyłącznie na lokalny serwer loopback."""

    def __init__(self, target_url):
        parsed = urlsplit(str(target_url or '').strip())
        if parsed.scheme not in ('http', 'https') or parsed.hostname not in ('127.0.0.1', 'localhost') or not parsed.port:
            raise ValueError('Tunel Cloudflare może wskazywać wyłącznie lokalny serwer na 127.0.0.1.')
        self.target_url = f'{parsed.scheme}://{parsed.hostname}:{parsed.port}'
        self.process = None
        self.url = ''
        self._ready = Event()
        self._registered = Event()
        self._error = ''
        self._reader = None

    @property
    def running(self):
        """Informuje, czy proces tunelu Cloudflare nadal działa w tle."""
        return self.process is not None and self.process.poll() is None

    def start(self, timeout=45.0):
        """Uruchamia szybki tunel Cloudflare, czeka na adres HTTPS i potwierdza propagację rekordu DNS."""
        binary = find_cloudflared()
        if not binary:
            raise RuntimeError(
                'Nie znaleziono programu cloudflared. Pobierz plik cloudflared.exe (Cloudflare) '
                'i umieść go w folderze vendor/cloudflared lub dodaj do zmiennej PATH.'
            )
        command = [binary, 'tunnel', '--url', self.target_url, '--no-autoupdate', '--no-chunked-encoding']
        if self.target_url.startswith('https://'):
            command.append('--no-tls-verify')
        self.url = ''
        self._error = ''
        self._ready.clear()
        self._registered.clear()
        DATA.mkdir(parents=True, exist_ok=True)
        cf_log_path = DATA / 'cloudflared.log'
        self.process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding='utf-8', errors='replace', creationflags=HIDDEN,
        )

        def pump():
            """Czyta logi procesu cloudflared w tle, zapisuje je na dysk i wychwytuje przydzielony adres tunelu."""
            lines = []
            try:
                assert self.process and self.process.stdout
                with cf_log_path.open('a', encoding='utf-8', errors='replace') as cf_log:
                    for line in self.process.stdout:
                        cf_log.write(line)
                        cf_log.flush()
                        text = line.strip()
                        lines.append(text)
                        if len(lines) > 40:
                            lines.pop(0)
                        match = _TRYCLOUDFLARE_RE.search(text)
                        if match and not self.url:
                            self.url = match.group(0)
                            self._ready.set()
                        if 'Registered tunnel connection' in text:
                            self._registered.set()
            except OSError:
                pass
            finally:
                if not self.url:
                    self._error = lines[-1] if lines else 'Tunel zakończył działanie przed przydzieleniem adresu.'
                    self._ready.set()
                self._registered.set()

        self._reader = Thread(target=pump, name='cloudflared-reader', daemon=True)
        self._reader.start()
        deadline = monotonic() + float(timeout)
        if not self._ready.wait(max(1.0, deadline - monotonic())):
            self.stop()
            raise RuntimeError('Przekroczono czas uruchamiania tunelu Cloudflare. Sprawdź połączenie z Internetem.')
        if not self.url:
            message = self._error
            self.stop()
            raise RuntimeError(f'Nie udało się uruchomić tunelu Cloudflare: {message}')
        # Oczekiwanie na rejestrację tunelu w Cloudflare Edge ORAZ propagację DNS przed ujawnieniem adresu URL,
        # aby otwarcie linku nie zatruło negatywnej pamięci podręcznej DNS systemu Windows wpisem NXDOMAIN.
        self._registered.wait(max(0.5, min(10.0, deadline - monotonic())))
        if not self.running:
            message = self._error or 'Proces cloudflared zakończył pracę przed rejestracją tunelu.'
            self.stop()
            raise RuntimeError(f'Nie udało się uruchomić tunelu Cloudflare: {message}')
        # Krótka przerwa dla autorytatywnego DNS Cloudflare przed pierwszym zapytaniem DoH.
        if monotonic() + 3.0 < deadline:
            Event().wait(2.5)
        host = urlsplit(self.url).hostname
        while host and monotonic() < deadline and self.running:
            if _doh_record_ready(host):
                # Chwila na synchronizację lokalnych resolverów i DNS operatora po publikacji rekordu.
                Event().wait(1.5)
                break
            Event().wait(1.0)
        if not self.running:
            self.stop()
            raise RuntimeError('Tunel Cloudflare zakończył działanie podczas rejestracji. Sprawdź runtime/cloudflared.log.')
        return self.url

    def stop(self):
        """Bezpiecznie zamyka proces tunelu Cloudflare i czyści zapamiętany adres."""
        proc = self.process
        self.process = None
        self.url = ''
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def register_csrf_origins(hosts, port, scheme='https'):
    """Dopisuje bieżące hosty i port serwera do listy zaufanych źródeł CSRF w ustawieniach Django."""
    from django.conf import settings
    origins = list(getattr(settings, 'CSRF_TRUSTED_ORIGINS', []))
    for host in hosts:
        for origin in (f'{scheme}://{host}:{port}', f'{scheme}://{host}'):
            if origin not in origins:
                origins.append(origin)
    settings.CSRF_TRUSTED_ORIGINS = origins


def serve_https(port, bind='0.0.0.0', *, port_file=None, init=False):
    """Uruchamia serwer WSGI Cheroot z TLS 1.2+, prywatnym CA oraz rozgłaszaniem UDP w sieci LAN."""
    from portable import environment, initialize, report_bound_port, switch_to_app_role
    from cheroot import wsgi
    from cheroot.ssl.builtin import BuiltinSSLAdapter
    hosts = addresses()
    folder = prepare_tls(hosts)
    os.environ['PK_SERVER_HOSTS'] = ','.join(hosts)
    os.environ['PK_SERVER_PORT'] = str(port)
    if init:
        initialize()
        switch_to_app_role()
    else:
        environment()
        import django
        django.setup()
    from django.core.wsgi import get_wsgi_application
    from admissions.mailing import email_dispatcher
    server = wsgi.Server((bind, port), get_wsgi_application(), numthreads=16, request_queue_size=64, timeout=10)
    adapter = BuiltinSSLAdapter(str(folder/'server.pem'), str(folder/'server-key.pem'))
    adapter.context.minimum_version = ssl.TLSVersion.TLSv1_2
    adapter.context.options |= getattr(ssl, 'OP_IGNORE_UNEXPECTED_EOF', 0)
    server.ssl_adapter = adapter
    server.max_request_body_size = 12 * 1024 * 1024
    with email_dispatcher():
        try:
            try:
                server.prepare()
            except OSError:
                # Cheroot zamyka nieudany nasłuch i zeruje gniazdo; dla launchera GUI ponawiamy na porcie przydzielonym przez system.
                if port_file is None or not port or server.socket is not None:
                    raise
                server.bind_addr = (bind, 0)
                server.prepare()
            actual_port = server.bind_addr[1]
            os.environ['PK_SERVER_PORT'] = str(actual_port)
            register_csrf_origins(hosts, actual_port, scheme='https')
            with advertise_team_server(bind, actual_port):
                report_bound_port(port_file, actual_port)
                server.serve()
        finally:
            server.stop()
