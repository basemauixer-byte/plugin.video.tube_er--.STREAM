"""Select advertised image variants locally; Kodi owns the image byte cache."""

from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from .resource_proxy import original_data

_selection = ContextVar('tube_er_thumbnail_selection', default=None)


@contextmanager
def thumbnail_selection():
    """Read quality lazily once per list; nested/concurrent lists stay independent."""
    token = _selection.set({})
    try:
        yield
    finally:
        _selection.reset(token)


_QUALITY_WIDTHS = {
    'maxres': 1280, 'maxresdefault': 1280, 'standard': 640, 'sddefault': 640,
    'high': 480, 'hqdefault': 480, 'medium': 320, 'mqdefault': 320,
    'default': 120,
}
_QUALITIES = {'high', 'balanced', 'economy', 'local'}


def image_quality(widgets=False, addon=None):
    # Read again after settings changes, including in a reused Python interpreter.
    if addon is None:
        import xbmcaddon
        addon = xbmcaddon.Addon('plugin.video.tube_er')
    general = addon.getSetting('interface.art_quality')
    if general == 'local':
        return 'local'
    if widgets:
        value = addon.getSetting('library.widget.art_quality')
        if value in _QUALITIES:
            return value
    if general in _QUALITIES:
        return general
    # Migration: keep the old high-resolution preference until a new mode is chosen.
    return 'legacy_standard' if addon.getSetting('interface.high_res_art').lower() == 'false' else 'high'


def thumbnail_candidates(values, depth=0):
    if depth > 4:
        return
    if isinstance(values, str):
        if values.strip():
            yield {'url': values}
    elif isinstance(values, dict):
        if isinstance(values.get('url'), str) and values['url'].strip():
            yield values
    elif isinstance(values, (list, tuple)):
        for value in values[:512]:
            yield from thumbnail_candidates(value, depth + 1)


def _width(image):
    try:
        width = int(image.get('width') or image.get('height') or 0)
        if 0 < width <= 100000:
            return width
    except (ValueError, TypeError, OverflowError):
        pass
    return _QUALITY_WIDTHS.get(str(image.get('quality', '')).lower(), 0)


def _current_quality():
    scope = _selection.get()
    if scope is None:
        return image_quality()
    if 'quality' not in scope:
        scope['quality'] = image_quality()
    return scope['quality']


def select_thumbnail(values, quality=None):
    """Select an advertised size for general artwork such as channel avatars."""
    if not values:
        return ''
    quality = quality or _current_quality()
    if quality == 'local':
        return ''
    images = list(thumbnail_candidates(values))
    if not images:
        return ''
    sized = [(image, width) for image in images if (width := _width(image))]
    if not sized:
        return images[0]['url']
    if quality == 'high':
        return max(sized, key=lambda row: row[1])[0]['url']
    target = 320 if quality == 'economy' else 480 if quality == 'legacy_standard' else 640
    below = [row for row in sized if row[1] <= target]
    return (max(below, key=lambda row: row[1]) if below else min(sized, key=lambda row: row[1]))[0]['url']


# Sizes for the common YouTube filename variants. Use dimensions advertised by
# the server when present, including 4:3 thumbnails with letterboxing.
_YOUTUBE_SIZES = {
    'default': (120, 90), 'mqdefault': (320, 180),
    'hqdefault': (480, 360), 'sddefault': (640, 480),
    'maxresdefault': (1280, 720), 'maxres': (1280, 720),
    '0': (480, 360), '1': (120, 90), '2': (120, 90), '3': (120, 90),
}
_VIDEO_TARGETS = {'economy': 320, 'legacy_standard': 480, 'balanced': 640}


def _video_dimensions(image):
    try:
        path = urlsplit(original_data(image['url'])).path
    except ValueError:
        path = ''
    filename = path.rsplit('/', 1)[-1].split('.', 1)[0].lower()
    if '/vi/' not in path and '/vi_webp/' not in path:
        filename = ''
    known_width, known_height = _YOUTUBE_SIZES.get(filename, (0, 0))
    width = known_width if not image.get('width') and known_width else _width(image)
    try:
        height = int(image.get('height') or 0)
    except (ValueError, TypeError, OverflowError):
        height = 0
    return width, height or known_height


def _pick_video_size(images, quality):
    if not images:
        return ''
    if quality == 'high':
        return max(images, key=lambda row: row[1])[0]
    target = _VIDEO_TARGETS[quality]
    near = [row for row in images if target * 3 / 4 <= row[1] <= target]
    larger = [row for row in images if row[1] > target]
    if near:
        return max(near, key=lambda row: row[1])[0]
    if larger:
        return min(larger, key=lambda row: row[1])[0]
    return max(images, key=lambda row: row[1])[0]


def select_video_artwork(values, quality=None, *, background=True):
    """Choose video art roles from metadata, without probing or inventing URLs."""
    quality = quality or _current_quality()
    if quality == 'local':
        return {}
    unique = {}
    for image in thumbnail_candidates(values):
        unique.setdefault(image['url'], image)
    candidates = [(url, *_video_dimensions(image)) for url, image in unique.items()]
    usable = [row for row in candidates if row[1] >= 240]
    wide = [row for row in usable if row[2] and 1.60 <= row[1] / row[2] <= 2.0]
    thumb = _pick_video_size(usable, quality) or next((url for url, width, _ in candidates if not width), '')
    landscape = _pick_video_size(wide, quality)
    fanart = ''
    if background and quality in ('high', 'balanced'):
        suitable = [row for row in wide if row[1] >= 960 and (quality == 'high' or row[1] <= 1280)]
        fanart = _pick_video_size(suitable, 'high')
    return {role: url for role, url in (('thumb', thumb), ('landscape', landscape), ('fanart', fanart)) if url}


def resolve_video_artworks(artworks, resolver, *, cancelled=None):
    """Rewrite artwork URLs in bounded, ordered batches while preserving roles."""
    urls = list(dict.fromkeys(url for artwork in artworks for url in artwork.values()))
    resolved = {}
    for start in range(0, len(urls), 200):
        if cancelled and cancelled():
            return []
        batch = urls[start:start + 200]
        rewritten = resolver(batch)
        if (not isinstance(rewritten, list) or len(rewritten) != len(batch)
                or any(not isinstance(url, str) for url in rewritten)):
            raise ValueError('Invalid artwork response')
        resolved.update(zip(batch, rewritten))
    if cancelled and cancelled():
        return []
    return [{role: resolved[url] for role, url in artwork.items() if resolved[url]} for artwork in artworks]
