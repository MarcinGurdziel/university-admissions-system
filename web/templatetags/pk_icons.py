"""Znaczniki szablonów Django generujące wektorowe ikony SVG oraz elementy graficzne PK.

Dostarcza spójne z aplikacją desktopową (Qt) ikony nawigacji bocznej, ozdobną wstęgę
kolorów wydziałowych, symbole kierunków studiów oraz ilustrację osiedla studenckiego.
Wykorzystywany w szablonach HTML portalu oraz w widoku wykładowców (``web/views_public.py``).
"""
import re

from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Kolory dekoracyjnej wstęgi wydziałowej Politechniki Krakowskiej.
RIBBON_COLORS = [
    '#65A52D', '#009548', '#FF7900', '#E76722', '#0075AC', '#00B5E8',
    '#00A992', '#003571', '#79479B', '#CD007B', '#EF008D',
]

# Przypisanie symboli graficznych do wydziałów oraz wybranych kierunków studiów.
FACULTY_MARKS = {
    'WA': 'building', 'WIiM': 'code', 'WIEiK': 'chip', 'WILiT': 'bridge',
    'WIMiF': 'lattice', 'WIŚiE': 'energy', 'WIiTCh': 'flask', 'WM': 'mechanism',
}
PROGRAMME_MARKS = {
    'Architektura krajobrazu': 'leaf', 'Matematyka stosowana': 'geometry',
    'Fizyka techniczna': 'geometry', 'Informatyka stosowana': 'code',
}


_NAV_PATHS = {
    'dashboard': '<rect x="4" y="4" width="6" height="6" rx="1.2"/><rect x="14" y="4" width="6" height="6" rx="1.2"/><rect x="4" y="14" width="6" height="6" rx="1.2"/><rect x="14" y="14" width="6" height="6" rx="1.2"/>',
    'catalog': '<rect x="4" y="4" width="6" height="6" rx="1.2"/><rect x="14" y="4" width="6" height="6" rx="1.2"/><rect x="4" y="14" width="6" height="6" rx="1.2"/><rect x="14" y="14" width="6" height="6" rx="1.2"/>',
    'applications': '<rect x="5" y="3" width="14" height="18" rx="2"/><line x1="8" y1="8" x2="16" y2="8"/><line x1="8" y1="12" x2="16" y2="12"/><line x1="8" y1="16" x2="16" y2="16"/>',
    'thresholds': '<rect x="5" y="3" width="14" height="18" rx="2"/><line x1="8" y1="8" x2="16" y2="8"/><line x1="8" y1="12" x2="16" y2="12"/><line x1="8" y1="16" x2="16" y2="16"/>',
    'timeline': '<circle cx="12" cy="12" r="9"/><polyline points="12,6 12,12 16,14"/>',
    'ranking': '<rect x="4" y="14" width="4" height="7" rx="1"/><rect x="10" y="9" width="4" height="12" rx="1"/><rect x="16" y="4" width="4" height="17" rx="1"/>',
    'discover': '<circle cx="12" cy="12" r="9"/><polygon points="16,7 13,14 7,17 10,10"/>',
    'campus': '<polygon points="3,8 12,3 21,8"/><line x1="6" y1="11" x2="6" y2="18"/><line x1="12" y1="11" x2="12" y2="18"/><line x1="18" y1="11" x2="18" y2="18"/><line x1="3" y1="21" x2="21" y2="21"/>',
    'krakow': '<path d="M12 21C10 18 5 13 5 9a7 7 0 0 1 14 0c0 4-5 9-7 12z"/><circle cx="12" cy="9" r="2.4"/>',
    'housing': '<rect x="5" y="3" width="14" height="18" rx="2"/><circle cx="9" cy="7" r="0.7" fill="currentColor"/><circle cx="15" cy="7" r="0.7" fill="currentColor"/><circle cx="9" cy="11" r="0.7" fill="currentColor"/><circle cx="15" cy="11" r="0.7" fill="currentColor"/><circle cx="9" cy="15" r="0.7" fill="currentColor"/><circle cx="15" cy="15" r="0.7" fill="currentColor"/><line x1="12" y1="18" x2="12" y2="21"/>',
    'lecturers': '<polygon points="3,6 12,2 21,6 12,10"/><line x1="21" y1="6" x2="21" y2="11"/><path d="M6.5 9.2V13c0 1.8 2.5 3 5.5 3s5.5-1.2 5.5-3V9.2"/><path d="M4.5 21a7.5 5 0 0 1 15 0"/>',
    'profile': '<circle cx="12" cy="7" r="4"/><path d="M4 21a8 7 0 0 1 16 0"/>',
    'notifications': '<path d="M6 11a6 6 0 0 1 12 0l1 7H5l1-7z"/><path d="M10 21a2 2 0 0 0 4 0"/>',
    'faq': '<path d="M4 5h16v12H9l-5 4z"/><path d="M10 9a2 2 0 1 1 3 2c-1 .6-1 1-1 1.5"/><path d="M12 15h.01"/>',
    'external': '<line x1="7" y1="17" x2="18" y2="6"/><polyline points="11,6 18,6 18,13"/>',
    'refresh': '<path d="M20 11a8 8 0 1 1-2.3-5.6"/><polyline points="20,4 20,10 14,10"/>',
    'upload': '<path d="M12 16V4"/><polyline points="7,9 12,4 17,9"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    'shield': '<path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6l7-3z"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42m0-14.14-1.42 1.42m-11.3 11.3-1.42 1.42"/>',
    'moon': '<path d="M20.9 13.35A9 9 0 1 1 10.65 3.1a7 7 0 0 0 10.25 10.25z"/>',
}
_NAV_ALIASES = {
    'commission_dashboard': 'dashboard',
    'commission_review': 'applications',
    'commission_offers': 'catalog',
    'commission_ranking': 'ranking',
    'commission_housing': 'housing',
    'security': 'shield',
    'commission_support': 'faq',
}


@register.simple_tag
def nav_icon(name, size=18):
    """Renderuje liniową ikonę nawigacji SVG o zadanym rozmiarze."""
    key = _NAV_ALIASES.get(name, name)
    inner = _NAV_PATHS.get(key, _NAV_PATHS['dashboard'])
    return mark_safe(
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" '
        f'style="flex-shrink:0;">{inner}</svg>'
    )


@register.simple_tag
def faculty_ribbon(height=9, flush=False):
    """Renderuje ozdobną wstęgę kolorów wydziałowych PK jako wektorowe SVG."""
    n = len(RIBBON_COLORS)
    w = 1100
    step = w / n
    h = 20
    skew = 18
    polys = []
    for i, color in enumerate(RIBBON_COLORS):
        x = i * step
        p1 = f'{x - skew:.1f},0 {x + step + skew:.1f},0 {x + step:.1f},{h} {x - skew * 2:.1f},{h}'
        p2 = f'{x:.1f},0 {x + step * 0.4:.1f},0 {x - skew:.1f},{h} {x - skew * 1.4:.1f},{h}'
        polys.append(f'<polygon points="{p1}" fill="{color}"/>')
        polys.append(f'<polygon points="{p2}" fill="rgba(255,255,255,0.11)"/>')
    radius = '0' if flush else '4px'
    return mark_safe(
        f'<div class="pk-ribbon" style="height:{height}px; border-radius:{radius}; overflow:hidden;" aria-hidden="true">'
        f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" width="100%" height="100%" style="display:block;">'
        f'{"".join(polys)}</svg></div>'
    )


def _mark_inner(kind):
    if kind == 'code':
        return ('<rect x="3" y="6" width="39" height="31" rx="3"/>'
                '<polyline points="17,15 11,21 17,27"/><polyline points="28,15 34,21 28,27"/>'
                '<line x1="25" y1="14" x2="20" y2="28"/>')
    if kind == 'chip':
        pins = ''.join(
            f'<line x1="{x}" y1="3" x2="{x}" y2="9"/><line x1="{x}" y1="37" x2="{x}" y2="43"/>'
            f'<line x1="3" y1="{x}" x2="9" y2="{x}"/><line x1="37" y1="{x}" x2="43" y2="{x}"/>'
            for x in (15, 23, 31)
        )
        return f'<rect x="9" y="9" width="28" height="28" rx="3"/><rect x="17" y="17" width="12" height="12"/>{pins}'
    if kind == 'lattice':
        dots = ''.join(f'<circle cx="{x}" cy="{y}" r="2.2" fill="currentColor"/>'
                       for x, y in ((10, 12), (25, 4), (37, 15), (22, 23), (6, 29), (32, 32), (17, 41)))
        return ('<polyline points="10,12 25,4 37,15 32,32 17,41 6,29 10,12 22,23 37,15"/>'
                '<line x1="22" y1="23" x2="32" y2="32"/><polyline points="6,29 22,23 25,4"/>' + dots)
    if kind == 'building':
        cols = ''.join(f'<line x1="{x}" y1="18" x2="{x}" y2="38"/>' for x in (10, 18, 28, 36))
        return f'<polygon points="3,17 23,5 43,17"/>{cols}<line x1="4" y1="39" x2="42" y2="39"/>'
    if kind == 'bridge':
        return ('<line x1="3" y1="34" x2="43" y2="34"/>'
                '<polyline points="12,40 12,20 23,5 34,20 34,40"/>'
                '<line x1="23" y1="5" x2="7" y2="33"/><line x1="23" y1="5" x2="39" y2="33"/>'
                '<line x1="23" y1="13" x2="23" y2="34"/>')
    if kind == 'energy':
        return '<polygon points="27,4 9,25 22,25 19,43 37,21 24,21"/>'
    if kind == 'flask':
        return ('<line x1="17" y1="5" x2="29" y2="5"/>'
                '<polyline points="19,5 19,18 7,37 9,41 37,41 39,37 27,18 27,5"/>'
                '<line x1="13" y1="29" x2="33" y2="29"/><circle cx="21" cy="34" r="2"/>')
    if kind == 'mechanism':
        teeth = ''.join(
            f'<line x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}"/>'
            for a, b in (((23, 5), (23, 11)), ((23, 35), (23, 41)), ((5, 23), (11, 23)), ((35, 23), (41, 23)),
                         ((10, 10), (14, 14)), ((36, 36), (32, 32)), ((36, 10), (32, 14)), ((10, 36), (14, 32)))
        )
        return f'<circle cx="23" cy="23" r="12"/><circle cx="23" cy="23" r="4"/>{teeth}'
    if kind == 'leaf':
        return ('<ellipse cx="23.5" cy="20.5" rx="10.5" ry="15.5"/>'
                '<polyline points="13,41 25,17 29,13"/><line x1="20" y1="29" x2="17" y2="19"/>'
                '<line x1="23" y1="24" x2="30" y2="23"/>')
    return '<polygon points="4,36 23,6 42,36"/><line x1="23" y1="6" x2="23" y2="36"/><circle cx="23" cy="26" r="6"/>'


def faculty_marks_svg_map():
    """Pojedyncze źródło prawdy dla ścieżek SVG symboli wydziałów (używane m.in. w widoku wykładowców)."""
    return {code: _mark_inner(kind) for code, kind in FACULTY_MARKS.items()}


@register.simple_tag
def programme_mark(name='', faculty='', color='#003571', compact=False):
    """Renderuje graficzny znak kierunku lub wydziału w kolorze wiodącym danego wydziału."""
    kind = PROGRAMME_MARKS.get(name, FACULTY_MARKS.get(faculty, 'geometry'))
    # Ochrona przed wstrzyknięciem nieprawidłowej wartości CSS w atrybucie style.
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', color or ''):
        color = '#003571'
    w, h = (44, 34) if compact else (78, 58)
    inner = _mark_inner(kind)
    return mark_safe(
        f'<span class="prog-mark faculty-accent faculty-tint" '
        f'style="width:{w}px; height:{h}px; --faculty-color:{color};" aria-hidden="true">'
        f'<svg width="{int(w * 0.56)}" height="{int(h * 0.68)}" viewBox="0 0 46 46" fill="none" stroke="currentColor" '
        f'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">{inner}</svg></span>'
    )


@register.simple_tag
def residence_illustration():
    """Renderuje dekoracyjną ilustrację SVG budynków mieszkalnych na kartach zakładki Akademiki."""
    return mark_safe(
        '<svg width="116" height="78" viewBox="0 0 126 84" aria-hidden="true" style="flex-shrink:0;">'
        '<circle cx="94" cy="32" r="27" fill="#CFE9EA"/>'
        '<rect x="13" y="35" width="21" height="36" rx="3" fill="#6297AB"/>'
        '<rect x="38" y="18" width="21" height="53" rx="3" fill="#214E74"/>'
        '<rect x="63" y="29" width="21" height="42" rx="3" fill="#337F8B"/>'
        '<rect x="88" y="40" width="21" height="31" rx="3" fill="#719E87"/>'
        '<g fill="#F2F8FC">'
        '<rect x="18" y="43" width="4" height="5" rx="1"/><rect x="25" y="43" width="4" height="5" rx="1"/>'
        '<rect x="18" y="53" width="4" height="5" rx="1"/><rect x="25" y="53" width="4" height="5" rx="1"/>'
        '<rect x="43" y="26" width="4" height="5" rx="1"/><rect x="50" y="26" width="4" height="5" rx="1"/>'
        '<rect x="43" y="36" width="4" height="5" rx="1"/><rect x="50" y="36" width="4" height="5" rx="1"/>'
        '<rect x="43" y="46" width="4" height="5" rx="1"/><rect x="50" y="46" width="4" height="5" rx="1"/>'
        '<rect x="43" y="56" width="4" height="5" rx="1"/><rect x="50" y="56" width="4" height="5" rx="1"/>'
        '<rect x="68" y="37" width="4" height="5" rx="1"/><rect x="75" y="37" width="4" height="5" rx="1"/>'
        '<rect x="68" y="47" width="4" height="5" rx="1"/><rect x="75" y="47" width="4" height="5" rx="1"/>'
        '<rect x="68" y="57" width="4" height="5" rx="1"/><rect x="75" y="57" width="4" height="5" rx="1"/>'
        '<rect x="93" y="48" width="4" height="5" rx="1"/><rect x="100" y="48" width="4" height="5" rx="1"/>'
        '<rect x="93" y="58" width="4" height="5" rx="1"/><rect x="100" y="58" width="4" height="5" rx="1"/>'
        '</g>'
        '<line x1="5" y1="73" x2="120" y2="73" stroke="#85A9AB" stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    )
