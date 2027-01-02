"""Panel redakcyjny (CMS): przechowywanie i walidacja treści informacyjnych oraz grafik spoza bazy SQL.

Ten plik pozwala administratorom edytować pozapunktowe sekcje portalu (Odkryj PK, Życie na PK,
Poznaj Kraków, wykładowcy, opisy kierunków, slajdy na pulpicie i linki uczelniane) oraz wgrywać
własne zdjęcia. Zmiany są zapisywane atomowo w plikach `editorial.json` i `editorial_media/`
wewnątrz `DATA_DIR` (dzięki czemu trafiają też do kopii zapasowych ZIP), a w razie braku nadpisań
automatycznie używane są domyślne treści z `admissions/content.py`.
"""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from django.conf import settings
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

from . import campus, content
from .catalog_data import FACULTIES
from .profiles import secure_link

_LOCK = Lock()
_CACHE = {'path': None, 'mtime_ns': None, 'data': {}}

FACULTY_CODES = {code for code, _, _ in FACULTIES}
KRAKOW_SLUGS = ('rynek', 'wawel', 'kazimierz', 'bulwary', 'zakrzowek', 'kopiec')
VALID_SECTIONS = ('discover', 'campus', 'krakow', 'links', 'lecturers', 'programme_stories', 'slides')

MAX_MEDIA_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MEDIA_NAME_RE = re.compile(r'^[a-f0-9]{16}\.(jpg|png)$')
ALLOWED_PIL_FORMATS = {'JPEG', 'PNG', 'WEBP'}
BUILTIN_ASSET_CATALOG = content.BUILTIN_ASSET_CATALOG


def editorial_path():
    """Zwraca ścieżkę do pliku JSON przechowującego nadpisania treści redakcyjnych."""
    return Path(settings.DATA_DIR) / 'editorial.json'


def media_dir():
    """Zwraca katalog na dysku, w którym zapisywane są oczyszczone zdjęcia wgrane przez CMS."""
    return Path(settings.DATA_DIR) / 'editorial_media'


def media_path(filename):
    """Rozwiązuje bezpieczną ścieżkę pliku w katalogu `editorial_media` (ochrona przed path traversal)."""
    name = str(filename or '').strip()
    if not MEDIA_NAME_RE.fullmatch(name):
        return None
    base = media_dir().resolve()
    target = (base / name).resolve()
    if not target.is_relative_to(base):
        return None
    return target


def builtin_assets():
    """Zwraca listę wbudowanych grafik PK i Krakowa dostępnych do wyboru w edytorze redakcyjnym."""
    return content.builtin_asset_items()


def image_url(ref, default=''):
    """Zamienia wewnętrzną referencję grafiki (`media/...` lub ścieżkę w `assets/`) na publiczny adres URL."""
    val = str(ref or '').strip() or str(default or '').strip()
    if not val:
        return ''
    if val.startswith('media/'):
        name = val.split('/', 1)[1]
        if MEDIA_NAME_RE.fullmatch(name):
            return '/api/editorial/media/' + name
        return ''
    return '/assets/' + val.lstrip('/')


def validate_image_ref(value, *, allow_empty=True, allow_builtin=True, label='Grafika'):
    """Weryfikuje referencję grafiki (`media/...` lub dozwolony wbudowany zasób w `assets/`)."""
    raw = str(value or '').strip().replace('\\', '/')
    if not raw:
        if allow_empty:
            return ''
        raise ValidationError(f'Pole „{label}” wymaga wyboru lub wgrania grafiki.')
    if raw.startswith('media/'):
        name = raw.split('/', 1)[1]
        target = media_path(name)
        if target is None or not target.is_file():
            raise ValidationError(f'Wybrany plik graficzny ({label}) nie istnieje na serwerze.')
        return 'media/' + name
    if allow_builtin:
        if '..' in raw.split('/') or raw.startswith('/'):
            raise ValidationError(f'Niepoprawna ścieżka grafiki w polu „{label}”.')
        base = content.assets_root().resolve()
        target = (base / raw).resolve()
        if (
            target.is_relative_to(base)
            and target.is_file()
            and target.suffix.lower() in {'.jpg', '.jpeg', '.png'}
            and not raw.startswith('brands/')
        ):
            return raw
    raise ValidationError(f'Nieobsługiwana lub niepoprawna grafika w polu „{label}”.')


def save_uploaded_media(uploaded, kind='photo'):
    """Waliduje przesłany obraz (JPG/PNG/WebP, maks. 5 MB), usuwa EXIF przez ponowne kodowanie i zapisuje atomowo."""
    if kind not in ('photo', 'banner', 'avatar'):
        raise ValidationError('Nieobsługiwany typ grafiki.')
    if uploaded is None:
        raise ValidationError('Wybierz plik graficzny (JPG, PNG lub WebP).')
    raw = uploaded.read(MAX_MEDIA_BYTES + 1)
    if not raw:
        raise ValidationError('Przesłany plik graficzny jest pusty.')
    if len(raw) > MAX_MEDIA_BYTES:
        raise ValidationError('Plik graficzny przekracza limit 5 MB.')
    try:
        probe = Image.open(BytesIO(raw))
        fmt = (probe.format or '').upper()
        if fmt not in ALLOWED_PIL_FORMATS:
            raise ValidationError('Obsługiwane formaty grafik to wyłącznie JPG, PNG oraz WebP.')
        probe.verify()
        img = Image.open(BytesIO(raw))
        if img.width <= 0 or img.height <= 0 or img.width > 12000 or img.height > 12000 or (img.width * img.height) > MAX_IMAGE_PIXELS:
            raise ValidationError('Rozdzielczość grafiki jest nieprawidłowa lub zbyt duża.')
        img = ImageOps.exif_transpose(img)
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ValidationError('Nie udało się odczytać pliku graficznego. Wybierz poprawny obraz JPG, PNG lub WebP.') from None

    # Ponowne zapisanie obrazu usuwa metadane EXIF/GPS i skaluje zdjęcie do bezpiecznego rozmiaru pod dany typ slajdu.
    has_alpha = 'A' in img.getbands() or (img.mode == 'P' and 'transparency' in img.info)
    if kind == 'avatar':
        img = ImageOps.fit(img, (512, 512), method=Image.Resampling.LANCZOS)
    elif kind == 'banner':
        img.thumbnail((1600, 1000), Image.Resampling.LANCZOS)
    else:
        img.thumbnail((1280, 960), Image.Resampling.LANCZOS)

    out = BytesIO()
    if has_alpha:
        clean = img.convert('RGBA')
        clean.save(out, format='PNG', optimize=True)
        ext = 'png'
    else:
        clean = img.convert('RGB')
        clean.save(out, format='JPEG', quality=86, optimize=True, progressive=True)
        ext = 'jpg'

    folder = media_dir()
    folder.mkdir(parents=True, exist_ok=True)
    filename = f'{uuid4().hex[:16]}.{ext}'
    target = folder / filename
    # Zapis przez plik tymczasowy i `replace()` gwarantuje, że na dysku nigdy nie pojawi się uszkodzony plik w połowie zapisu.
    with NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False) as stream:
        pending = Path(stream.name)
        stream.write(out.getvalue())
    try:
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    return 'media/' + filename


def _load_raw():
    """Odczytuje plik `editorial.json` z pamięcią podręczną unieważnianą po zmianie `mtime_ns`."""
    path = editorial_path()
    with _LOCK:
        try:
            stat = path.stat()
        except OSError:
            _CACHE.update(path=str(path), mtime_ns=None, data={})
            return {}
        if _CACHE['path'] == str(path) and _CACHE['mtime_ns'] == stat.st_mtime_ns:
            return deepcopy(_CACHE['data'])
        try:
            parsed = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(parsed, dict):
                parsed = {}
        except (OSError, ValueError):
            parsed = {}
        _CACHE.update(path=str(path), mtime_ns=stat.st_mtime_ns, data=parsed)
        return deepcopy(parsed)


def _save_raw(data):
    """Zapisuje `editorial.json` atomowo przez plik tymczasowy i odświeża pamięć podręczną."""
    path = editorial_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    with _LOCK:
        with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
        try:
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        _CACHE.update(path=str(path), mtime_ns=mtime_ns, data=deepcopy(data))


def _req_url(value, label):
    url = str(value or '').strip()
    if not url:
        raise ValidationError(f'Pole „{label}” wymaga poprawnego adresu HTTPS.')
    try:
        return secure_link(url)
    except ValidationError:
        raise ValidationError(f'Pole „{label}” musi zawierać poprawny adres HTTPS (https://…).') from None


def _opt_url(value, label):
    url = str(value or '').strip()
    if not url:
        return ''
    return _req_url(url, label)


def _req_text(value, label, max_len=500):
    text = ' '.join(str(value or '').split())
    if not text or len(text) > max_len:
        raise ValidationError(f'Pole „{label}” jest wymagane (maks. {max_len} znaków).')
    return text


def _opt_text(value, label, max_len=240):
    text = ' '.join(str(value or '').split())
    if len(text) > max_len:
        raise ValidationError(f'Pole „{label}” może mieć najwyżej {max_len} znaków.')
    return text


def _clean_cards(items, *, max_items=12):
    if not isinstance(items, list) or not items or len(items) > max_items:
        raise ValidationError(f'Podaj od 1 do {max_items} kafelków.')
    cleaned = []
    for idx, row in enumerate(items, 1):
        if not isinstance(row, dict):
            raise ValidationError(f'Niepoprawny format kafelka #{idx}.')
        cleaned.append({
            'title': _req_text(row.get('title'), f'Tytuł kafelka #{idx}', 120),
            'description': _req_text(row.get('description'), f'Opis kafelka #{idx}', 600),
            'action': _req_text(row.get('action'), f'Tekst przycisku #{idx}', 80),
            'url': _req_url(row.get('url'), f'Link kafelka #{idx}'),
        })
    return cleaned


def _clean_hero(hero_in, defaults, *, label='Baner'):
    if not isinstance(hero_in, dict):
        return deepcopy(defaults)
    image = validate_image_ref(hero_in.get('image') or defaults['image'], allow_empty=False, label=f'Zdjęcie ({label})')
    return {
        'title': _req_text(hero_in.get('title', defaults['title']), f'Tytuł ({label})', 120),
        'subtitle': _req_text(hero_in.get('subtitle', defaults['subtitle']), f'Opis ({label})', 360),
        'image': image,
        'credit_text': _opt_text(hero_in.get('credit_text', defaults.get('credit_text', '')), f'Podpis zdjęcia ({label})', 180),
        'credit_url': _opt_url(hero_in.get('credit_url', defaults.get('credit_url', '')), f'Źródło zdjęcia ({label})'),
    }


def default_discover():
    """Zwraca domyślną treść sekcji „Odkryj PK” przed zastosowaniem zmian z CMS."""
    return content.default_editorial_data()['discover']


def default_campus():
    """Zwraca domyślną treść sekcji „Życie na PK” przed zastosowaniem zmian z CMS."""
    return content.default_editorial_data()['campus']


def default_krakow():
    """Zwraca domyślną treść przewodnika „Poznaj Kraków” przed zastosowaniem zmian z CMS."""
    return content.default_editorial_data()['krakow']


def default_slides():
    """Zwraca domyślną listę slajdów karuzeli wyświetlanej na Pulpicie."""
    return content.default_editorial_data()['slides']


def default_links():
    """Zwraca domyślny słownik oficjalnych linków uczelnianych i planów zajęć wydziałów."""
    return content.default_editorial_data()['links']


def default_programme_stories():
    """Zwraca domyślne opisy redakcyjne („O kierunku”) dla poszczególnych kierunków studiów."""
    return content.default_editorial_data()['programme_stories']


def default_lecturers():
    """Zwraca domyślny katalog sylwetek wykładowców przed zastosowaniem zmian z CMS."""
    return content.default_editorial_data()['lecturers']


def get_discover():
    """Zwraca aktualną zawartość sekcji „Odkryj PK” (domyślną połączoną z nadpisaniami administratora)."""
    base = default_discover()
    saved = _load_raw().get('discover')
    if isinstance(saved, dict):
        if isinstance(saved.get('hero'), dict):
            base['hero'].update({k: v for k, v in saved['hero'].items() if k in base['hero'] and isinstance(v, str)})
        if isinstance(saved.get('links'), dict):
            base['links'].update({k: v for k, v in saved['links'].items() if k in base['links'] and isinstance(v, str) and v})
        if isinstance(saved.get('cards'), list) and saved['cards']:
            base['cards'] = saved['cards']
    base['hero']['image_url'] = image_url(base['hero']['image'], 'kampus-pk.jpg')
    return base


def get_campus():
    """Zwraca aktualną zawartość sekcji „Życie na PK” wraz z adresem URL grafiki banera."""
    base = default_campus()
    saved = _load_raw().get('campus')
    if isinstance(saved, dict):
        if isinstance(saved.get('hero'), dict):
            base['hero'].update({k: v for k, v in saved['hero'].items() if k in base['hero'] and isinstance(v, str)})
        if isinstance(saved.get('links'), dict):
            base['links'].update({k: v for k, v in saved['links'].items() if k in base['links'] and isinstance(v, str) and v})
        if isinstance(saved.get('cards'), list) and saved['cards']:
            base['cards'] = saved['cards']
    base['hero']['image_url'] = image_url(base['hero']['image'], 'kampus-pk.jpg')
    return base


def get_krakow():
    """Zwraca aktualną zawartość przewodnika „Poznaj Kraków” wraz ze zdjęciami i licencjami miejsc."""
    base = default_krakow()
    credits = content.krakow_credits()
    saved = _load_raw().get('krakow')
    if isinstance(saved, dict):
        if isinstance(saved.get('hero'), dict):
            base['hero'].update({k: v for k, v in saved['hero'].items() if k in base['hero'] and isinstance(v, str)})
        if isinstance(saved.get('links'), dict):
            base['links'].update({k: v for k, v in saved['links'].items() if k in base['links'] and isinstance(v, str) and v})
        if isinstance(saved.get('sections'), list) and saved['sections']:
            normalized = []
            for sec in saved['sections']:
                if not isinstance(sec, dict):
                    continue
                places = []
                for p in sec.get('places') or []:
                    if not isinstance(p, dict):
                        continue
                    slug = str(p.get('slug') or 'rynek')
                    img = str(p.get('image') or '').strip() or (f'krakow/{slug}.jpg' if slug in KRAKOW_SLUGS else 'krakow/rynek.jpg')
                    meta = credits.get(slug) if img == f'krakow/{slug}.jpg' else None
                    place = {
                        'slug': slug,
                        'image': img,
                        'image_url': image_url(img, 'krakow/rynek.jpg'),
                        'title': p.get('title', ''),
                        'description': p.get('description', ''),
                        'action': p.get('action', ''),
                        'url': p.get('url', ''),
                        'credit_author': p.get('credit_author', (meta or {}).get('author', '')),
                        'credit_license': p.get('credit_license', (meta or {}).get('license', '')),
                        'credit_source': p.get('credit_source', (meta or {}).get('source', '')),
                        'credit_license_url': p.get('credit_license_url', (meta or {}).get('license_url', '')),
                    }
                    places.append(place)
                if places:
                    normalized.append({'title': sec.get('title', ''), 'places': places})
            if normalized:
                base['sections'] = normalized
    base['hero']['image_url'] = image_url(base['hero']['image'], 'krakow/panorama.jpg')
    for sec in base['sections']:
        for p in sec['places']:
            p.setdefault('image', f"krakow/{p.get('slug', 'rynek')}.jpg")
            p['image_url'] = image_url(p['image'], 'krakow/rynek.jpg')
    return base


def get_slides():
    """Zwraca aktualną listę slajdów karuzeli na Pulpicie (z CMS lub domyślną)."""
    saved = _load_raw().get('slides')
    if isinstance(saved, list) and saved:
        items = []
        for s in saved:
            if not isinstance(s, dict):
                continue
            img = str(s.get('image') or s.get('path') or '').strip()
            if not img:
                continue
            items.append({
                'image': img,
                'path': img,
                'title': str(s.get('title') or ''),
                'credit': str(s.get('credit') or ''),
                'url': image_url(img),
            })
        if items:
            return items
    return default_slides()


def get_links():
    """Zwraca aktualny zestaw linków uczelnianych (akademiki, plany zajęć, media PK)."""
    base = default_links()
    saved = _load_raw().get('links')
    if isinstance(saved, dict):
        for k in list(base.keys()):
            if k == 'department_plans':
                if isinstance(saved.get('department_plans'), dict):
                    for code in base['department_plans']:
                        val = saved['department_plans'].get(code)
                        if isinstance(val, str) and val:
                            base['department_plans'][code] = val
            elif isinstance(saved.get(k), str) and saved[k]:
                base[k] = saved[k]
    return base


def get_programme_stories():
    """Zwraca mapę aktualnych opisów redakcyjnych i zdjęć nagłówkowych dla kierunków studiów."""
    base = default_programme_stories()
    saved = _load_raw().get('programme_stories')
    if isinstance(saved, dict):
        for name, item in saved.items():
            if isinstance(item, dict):
                prev = base.get(name, {'lead': '', 'project': '', 'career': '', 'image': ''})
                base[name] = {
                    'lead': item['lead'] if isinstance(item.get('lead'), str) else prev['lead'],
                    'project': item['project'] if isinstance(item.get('project'), str) else prev['project'],
                    'career': item['career'] if isinstance(item.get('career'), str) else prev['career'],
                    'image': item['image'] if isinstance(item.get('image'), str) else prev.get('image', ''),
                }
    return base


def get_lecturers():
    """Zwraca aktualny katalog wykładowców wraz z ewentualnymi zdjęciami wgranymi w CMS."""
    base = default_lecturers()
    saved = _load_raw().get('lecturers')
    if isinstance(saved, dict):
        if isinstance(saved.get('radon_url'), str) and saved['radon_url']:
            base['repository']['url'] = saved['radon_url']
        if isinstance(saved.get('people'), list) and saved['people']:
            people = []
            for p in saved['people']:
                row = dict(p)
                photo = str(row.get('photo') or '').strip()
                row['photo'] = photo
                row['photo_url'] = image_url(photo) if photo else ''
                people.append(row)
            base['people'] = people
    return base


def all_editorial():
    """Zwraca kompletny pakiet wszystkich sekcji redakcyjnych i katalog wbudowanych grafik dla API/portalu."""
    return {
        'discover': get_discover(),
        'campus': get_campus(),
        'krakow': get_krakow(),
        'slides': get_slides(),
        'links': get_links(),
        'programme_stories': get_programme_stories(),
        'lecturers': get_lecturers(),
        'builtin_assets': builtin_assets(),
    }


def save_discover(payload):
    """Waliduje i zapisuje zmiany sekcji „Odkryj PK” (baner, linki i kafelki) w pliku CMS."""
    if not isinstance(payload, dict):
        raise ValidationError('Niepoprawne dane sekcji „Odkryj PK”.')
    current = get_discover()
    hero = _clean_hero(payload.get('hero'), current['hero'], label='Odkryj PK') if 'hero' in payload else {
        k: current['hero'][k] for k in ('title', 'subtitle', 'image', 'credit_text', 'credit_url')
    }
    links_in = payload.get('links') or current['links']
    links = {
        'informator_url': _req_url(links_in.get('informator_url'), 'Link do informatora'),
        'syllabus_url': _req_url(links_in.get('syllabus_url'), 'Link do sylabusów'),
        'pg_source': _req_url(links_in.get('pg_source'), 'Link do oferty podyplomowej'),
        'fees_url': _req_url(links_in.get('fees_url'), 'Link do opłat'),
    }
    cards = _clean_cards(payload.get('cards', current['cards']), max_items=10)
    raw = _load_raw()
    raw['discover'] = {'hero': hero, 'links': links, 'cards': cards}
    _save_raw(raw)
    return get_discover()


def save_campus(payload):
    """Waliduje i zapisuje zmiany sekcji „Życie na PK” (baner, linki kampusowe i kafelki)."""
    if not isinstance(payload, dict):
        raise ValidationError('Niepoprawne dane sekcji „Życie na PK”.')
    current = get_campus()
    hero = _clean_hero(payload.get('hero'), current['hero'], label='Życie na PK') if 'hero' in payload else {
        k: current['hero'][k] for k in ('title', 'subtitle', 'image', 'credit_text', 'credit_url')
    }
    links_in = payload.get('links') or current['links']
    links = {
        'campus_url': _req_url(links_in.get('campus_url'), 'Link do kampusów'),
        'campus_map': _req_url(links_in.get('campus_map'), 'Link do mapy kampusów'),
    }
    cards = _clean_cards(payload.get('cards', current['cards']), max_items=12)
    raw = _load_raw()
    raw['campus'] = {'hero': hero, 'links': links, 'cards': cards}
    _save_raw(raw)
    return get_campus()


def save_krakow(payload):
    """Waliduje i zapisuje zmiany przewodnika „Poznaj Kraków” (baner, linki oraz sekcje z miejscami)."""
    if not isinstance(payload, dict):
        raise ValidationError('Niepoprawne dane sekcji „Poznaj Kraków”.')
    current = get_krakow()
    hero = _clean_hero(payload.get('hero'), current['hero'], label='Poznaj Kraków') if 'hero' in payload else {
        k: current['hero'][k] for k in ('title', 'subtitle', 'image', 'credit_text', 'credit_url')
    }
    links_in = payload.get('links') or current['links']
    links = {
        'tourism_url': _req_url(links_in.get('tourism_url'), 'Przewodnik miejski'),
        'city_map_url': _req_url(links_in.get('city_map_url'), 'Mapa miasta'),
    }
    sections_in = payload.get('sections', current['sections'])
    if not isinstance(sections_in, list) or not 1 <= len(sections_in) <= 6:
        raise ValidationError('Podaj od 1 do 6 sekcji miejsc w Krakowie.')
    credits = content.krakow_credits()
    sections = []
    for s_idx, sec in enumerate(sections_in, 1):
        if not isinstance(sec, dict):
            raise ValidationError(f'Niepoprawna sekcja #{s_idx}.')
        s_title = _req_text(sec.get('title'), f'Nazwa sekcji #{s_idx}', 100)
        places_in = sec.get('places')
        if not isinstance(places_in, list) or not 1 <= len(places_in) <= 9:
            raise ValidationError(f'Sekcja „{s_title}” musi mieć od 1 do 9 miejsc.')
        places = []
        for p_idx, place in enumerate(places_in, 1):
            if not isinstance(place, dict):
                raise ValidationError(f'Niepoprawne miejsce #{p_idx} w sekcji „{s_title}”.')
            raw_slug = re.sub(r'[^a-z0-9_-]', '', str(place.get('slug', '')).strip().lower())
            raw_image = str(place.get('image') or '').strip()
            if not raw_image:
                if raw_slug in KRAKOW_SLUGS:
                    raw_image = f'krakow/{raw_slug}.jpg'
                else:
                    raise ValidationError(f'Wybierz lub wgraj zdjęcie dla miejsca #{p_idx}.')
            image = validate_image_ref(raw_image, allow_empty=False, label=f'Zdjęcie miejsca #{p_idx}')
            slug = raw_slug or f'place-{s_idx}-{p_idx}'
            default_meta = credits.get(slug) if image == f'krakow/{slug}.jpg' else None
            c_author = _opt_text(place.get('credit_author', (default_meta or {}).get('author', '')), 'Autor zdjęcia', 120)
            c_lic = _opt_text(place.get('credit_license', (default_meta or {}).get('license', '')), 'Licencja zdjęcia', 80)
            c_src = _opt_url(place.get('credit_source', (default_meta or {}).get('source', '')), 'Źródło zdjęcia')
            c_lic_url = _opt_url(place.get('credit_license_url', (default_meta or {}).get('license_url', '')), 'Link do licencji')
            places.append({
                'slug': slug,
                'image': image,
                'title': _req_text(place.get('title'), f'Nazwa miejsca #{p_idx}', 100),
                'description': _req_text(place.get('description'), f'Opis miejsca #{p_idx}', 500),
                'action': _req_text(place.get('action'), f'Tekst przycisku #{p_idx}', 60),
                'url': _req_url(place.get('url'), f'Link miejsca #{p_idx}'),
                'credit_author': c_author,
                'credit_license': c_lic,
                'credit_source': c_src,
                'credit_license_url': c_lic_url,
            })
        sections.append({'title': s_title, 'places': places})
    raw = _load_raw()
    raw['krakow'] = {'hero': hero, 'links': links, 'sections': sections}
    _save_raw(raw)
    return get_krakow()


def save_slides(payload):
    """Waliduje i zapisuje od 1 do 10 slajdów karuzeli wyświetlanej na stronie głównej."""
    items_in = payload.get('slides') if isinstance(payload, dict) else payload
    if not isinstance(items_in, list) or not 1 <= len(items_in) <= 10:
        raise ValidationError('Karuzela na Pulpicie wymaga od 1 do 10 slajdów.')
    cleaned = []
    for idx, row in enumerate(items_in, 1):
        if not isinstance(row, dict):
            raise ValidationError(f'Niepoprawny format slajdu #{idx}.')
        image = validate_image_ref(row.get('image') or row.get('path'), allow_empty=False, label=f'Grafika slajdu #{idx}')
        cleaned.append({
            'image': image,
            'title': _req_text(row.get('title'), f'Tytuł slajdu #{idx}', 120),
            'credit': _opt_text(row.get('credit', ''), f'Podpis slajdu #{idx}', 180),
        })
    raw = _load_raw()
    raw['slides'] = cleaned
    _save_raw(raw)
    return get_slides()


def save_links(payload):
    """Waliduje (wymagając protokołu HTTPS) i zapisuje linki uczelniane oraz plany zajęć wydziałów."""
    if not isinstance(payload, dict):
        raise ValidationError('Niepoprawne dane linków uczelnianych.')
    defaults = default_links()
    labels = {
        'housing_url': 'Akademiki PK',
        'housing_fees': 'Cennik akademików',
        'housing_map': 'Osiedle i mapa akademików',
        'accounts': 'Aktywacja konta PK',
        'delta': 'System Delta',
        'adapciak': 'Adapciak',
        'schedules': 'Informacje dla studentów / plany',
        'library_url': 'Biblioteka PK',
        'podcast': 'Podcast YouTube',
        'podcast_spotify': 'Podcast Spotify',
        'facebook': 'Facebook PK',
        'instagram': 'Instagram PK',
        'pk_media': 'Media PK',
        'radio': 'Radio Nowinki',
    }
    cleaned = {}
    for key, label in labels.items():
        cleaned[key] = _req_url(payload.get(key, defaults[key]), label)
    plans_in = payload.get('department_plans') or {}
    plans = {}
    for code in defaults['department_plans']:
        plans[code] = _req_url(plans_in.get(code, defaults['department_plans'][code]), f'Plan zajęć {code}')
    cleaned['department_plans'] = plans
    raw = _load_raw()
    raw['links'] = cleaned
    _save_raw(raw)
    return get_links()


def save_programme_story(program_name, lead, project, career, *, image=None):
    """Zapisuje lub czyści opis redakcyjny oraz opcjonalne zdjęcie nagłówkowe wskazanego kierunku."""
    name = _req_text(program_name, 'Nazwa kierunku', 200)
    lead_c = ' '.join(str(lead or '').split())
    proj_c = ' '.join(str(project or '').split())
    car_c = ' '.join(str(career or '').split())
    if any(len(v) > 1200 for v in (lead_c, proj_c, car_c)):
        raise ValidationError('Każdy opis sekcji „O kierunku” może mieć najwyżej 1200 znaków.')
    raw = _load_raw()
    stories = dict(raw.get('programme_stories') or {})
    existing = stories.get(name) if isinstance(stories.get(name), dict) else {}
    if image is None:
        img_c = str(existing.get('image') or '')
    else:
        img_c = validate_image_ref(image, allow_empty=True, label='Zdjęcie nagłówkowe kierunku')
    if lead_c or proj_c or car_c or img_c:
        stories[name] = {'lead': lead_c, 'project': proj_c, 'career': car_c, 'image': img_c}
    else:
        stories.pop(name, None)
    raw['programme_stories'] = stories
    _save_raw(raw)
    return stories.get(name)


def save_lecturers(payload):
    """Waliduje i zapisuje sylwetki wykładowców, gwarantując co najmniej jedną osobę na każdy wydział."""
    if not isinstance(payload, dict):
        raise ValidationError('Niepoprawne dane modułu „Poznaj wykładowców”.')
    radon_url = _req_url(payload.get('radon_url', default_lecturers()['repository']['url']), 'Link RAD-on / POL-on')
    people_in = payload.get('people')
    if not isinstance(people_in, list) or not people_in or len(people_in) > 48:
        raise ValidationError('Podaj od 1 do 48 sylwetek prowadzących.')
    cleaned = []
    seen_ids = set()
    by_faculty = {code: 0 for code in FACULTY_CODES}
    for idx, p in enumerate(people_in, 1):
        if not isinstance(p, dict):
            raise ValidationError(f'Niepoprawny rekord sylwetki #{idx}.')
        faculty = str(p.get('faculty', '')).strip()
        if faculty not in FACULTY_CODES:
            raise ValidationError(f'Nieznany wydział przy sylwetce #{idx}.')
        raw_id = ''.join(ch for ch in str(p.get('id', '')).strip().lower() if ch.isalnum() or ch in '-_')
        if not raw_id:
            raw_id = f'staff-{faculty.lower()}-{idx}'
        if raw_id in seen_ids:
            raise ValidationError(f'Zduplikowany identyfikator sylwetki: {raw_id}.')
        seen_ids.add(raw_id)
        try:
            semester = int(p.get('semester', 3))
        except (TypeError, ValueError):
            raise ValidationError(f'Semestr sylwetki #{idx} musi być liczbą całkowitą 1–10.') from None
        if not 1 <= semester <= 10:
            raise ValidationError(f'Semestr sylwetki #{idx} musi mieścić się w zakresie 1–10.')
        themes_raw = p.get('themes')
        if isinstance(themes_raw, str):
            themes = [t.strip() for t in themes_raw.split(',') if t.strip()]
        elif isinstance(themes_raw, list):
            themes = [' '.join(str(t).split()) for t in themes_raw if str(t).strip()]
        else:
            themes = []
        if not 1 <= len(themes) <= 3 or any(len(t) > 40 for t in themes):
            raise ValidationError(f'Sylwetka #{idx} wymaga od 1 do 3 krótkich tematów badań (do 40 znaków każdy).')
        works_in = p.get('works')
        if isinstance(works_in, list) and works_in and isinstance(works_in[0], dict):
            w_kind = _req_text(works_in[0].get('kind', 'Publikacja'), f'Rodzaj dorobku #{idx}', 60)
            w_title = _req_text(works_in[0].get('title', ''), f'Tytuł dorobku #{idx}', 180)
        else:
            w_kind = _req_text(p.get('work_kind', 'Publikacja'), f'Rodzaj dorobku #{idx}', 60)
            w_title = _req_text(p.get('work_title', ''), f'Tytuł dorobku #{idx}', 180)
        avatar_raw = p.get('avatar', idx - 1)
        try:
            avatar = int(avatar_raw) % 18
        except (TypeError, ValueError):
            avatar = (idx - 1) % 18
        photo = validate_image_ref(p.get('photo', ''), allow_empty=True, allow_builtin=False, label=f'Zdjęcie wykładowcy #{idx}')
        cleaned.append({
            'id': raw_id,
            'faculty': faculty,
            'name': _req_text(p.get('name'), f'Imię i nazwisko #{idx}', 100),
            'focus': _req_text(p.get('focus'), f'Hasło przewodnie #{idx}', 100),
            'course': _req_text(p.get('course'), f'Przedmiot #{idx}', 120),
            'program': _req_text(p.get('program'), f'Kierunek #{idx}', 150),
            'degree': 'I',
            'semester': semester,
            'bio': _req_text(p.get('bio'), f'Opis sylwetki #{idx}', 500),
            'exercise': _req_text(p.get('exercise'), f'Przykładowe zajęcia #{idx}', 500),
            'themes': themes,
            'works': [{'kind': w_kind, 'title': w_title, 'illustrative': True}],
            'quote': _req_text(p.get('quote'), f'Wiadomość do kandydata #{idx}', 400),
            'avatar': avatar,
            'photo': photo,
            'illustrative': True,
            'external_person_id': None,
        })
        by_faculty[faculty] += 1
    empty_faculties = [code for code, cnt in by_faculty.items() if cnt == 0]
    if empty_faculties:
        raise ValidationError('Każdy wydział musi mieć co najmniej jedną sylwetkę. Brak dla: ' + ', '.join(sorted(empty_faculties)))
    raw = _load_raw()
    raw['lecturers'] = {'radon_url': radon_url, 'people': cleaned}
    _save_raw(raw)
    return get_lecturers()


def reset_section(section):
    """Usuwa nadpisania wskazanej sekcji (lub wszystkich sekcji) i przywraca treści domyślne."""
    if section != 'all' and section not in VALID_SECTIONS:
        raise ValidationError('Nieznana sekcja treści do przywrócenia.')
    raw = _load_raw()
    if section == 'all':
        raw = {}
    else:
        raw.pop(section, None)
    _save_raw(raw)
    return all_editorial()
