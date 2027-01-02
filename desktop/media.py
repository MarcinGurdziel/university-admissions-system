"""Buforowana ładowarka zdjęć i grafik redakcyjnych dla całej aplikacji desktopowej.

Odpowiada za wczytywanie obrazów zarówno z wbudowanego katalogu assets, jak i własnych zdjęć
wgranych przez administratora na serwer (/editorial/media/...). Trzyma wczytane obrazy w pamięci
podręcznej, dzięki czemu przełączanie kart i stron w discover.py, krakow.py czy cms_dialogs.py jest płynne.
"""
from PySide6.QtGui import QPixmap
from portable import ROOT

_CACHE = {}


def load_editorial_pixmap(client, ref, fallback=''):
    """Wczytuje i buforuje QPixmap dla referencji redakcyjnej ('kampus-pk.jpg' lub 'media/<hex>.jpg')."""
    target = str(ref or '').strip().replace('\\', '/')
    if not target:
        target = str(fallback or '').strip().replace('\\', '/')
    if not target:
        return QPixmap()

    base_key = getattr(client, 'base_url', '') if target.startswith('media/') else 'assets'
    key = (base_key, target)
    cached = _CACHE.get(key)
    if cached is not None and not cached.isNull():
        return cached

    pm = QPixmap()
    if target.startswith('media/'):
        name = target.split('/', 1)[1]
        # Odrzucamy próby wyjścia poza katalog mediów (path traversal) przed wysłaniem żądania.
        if client is not None and name and '/' not in name and '..' not in name:
            try:
                raw = client.request('/editorial/media/' + name, binary=True)
                if raw:
                    pm.loadFromData(raw)
            except Exception:
                pm = QPixmap()
    else:
        path = ROOT / 'assets' / target
        if path.is_file():
            pm = QPixmap(str(path))

    if not pm.isNull():
        # Ograniczamy liczbę buforowanych bitmap, aby długie przeglądanie CMS nie przepełniało pamięci RAM.
        if len(_CACHE) > 120:
            _CACHE.clear()
        _CACHE[key] = pm
        return pm

    if fallback and fallback != target:
        return load_editorial_pixmap(client, fallback, '')
    return QPixmap()


def seed_pixmap_cache(client, ref, file_path):
    """Natychmiast zapisuje lokalnie wgrany plik obrazu w pamięci podręcznej po jego wysłaniu na serwer."""
    pm = QPixmap(str(file_path))
    if not pm.isNull() and ref:
        base_key = getattr(client, 'base_url', '') if str(ref).startswith('media/') else 'assets'
        _CACHE[(base_key, str(ref))] = pm
    return pm


def builtin_asset_items():
    """Zwraca metadane wbudowanych grafik PK i Krakowa bez konieczności inicjalizacji Django."""
    from admissions.content import builtin_asset_items as _shared_items
    return _shared_items()
