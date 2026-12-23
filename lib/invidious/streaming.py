"""Playback policy and conversion of this instance's Invidious API responses."""
import re
from http.cookiejar import MozillaCookieJar, LoadError
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode

from .artwork import select_thumbnail, thumbnail_candidates


def add_youtube_cookies(request, cookie_file):
    host = urlsplit(request.full_url).hostname or ''
    if host != 'youtube.com' and not host.endswith('.youtube.com'):
        return
    try:
        jar = MozillaCookieJar(cookie_file)
        jar.load(ignore_discard=True, ignore_expires=True)
        for cookie in jar:
            # Browser Netscape exports use zero for a session cookie.
            if cookie.expires == 0:
                cookie.expires = None
                cookie.discard = True
        # CookieJar enforces domain/path/secure/expiry and uses unredirected headers.
        # Never concatenate the browser's cookies from unrelated sites.
        jar.add_cookie_header(request)
    except (OSError, LoadError, ValueError):
        return


def caption_url(url, target=None):
    # Caption parameters belong to the upstream URL, not the proxy's opaque key.
    from .resource_proxy import original_data, media_url
    parts = urlsplit(original_data(url))
    query = [(key, value) for key, value in parse_qsl(parts.query)
             if key != 'fmt' and (target is None or key != 'tlang')]
    query.append(('fmt', 'vtt'))
    if target:
        query.append(('tlang', target))
    return media_url(urlunsplit(parts._replace(query=urlencode(query))))


def resolve_playback(mode, callbacks, on_failure=None):
    routes = {'auto': ('server', 'local'), 'server': ('server',),
              'local': ('local',), 'service': ('service',)}
    for route in routes.get(mode, routes['auto']):
        try:
            result = callbacks[route]()
            if result and result.get('url'):
                return result
        except Exception as error:
            if on_failure:
                on_failure(route, type(error).__name__)
    return None


def _number(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _http_url(value, base):
    url = urljoin(base, value or '')
    parts = urlsplit(url)
    return url if value and parts.scheme in ('http', 'https') and parts.netloc else None


def _range(value):
    if isinstance(value, dict):
        start, end = value.get('start'), value.get('end')
    elif isinstance(value, str) and re.fullmatch(r'\d+-\d+', value):
        start, end = value.split('-')
    else:
        return None
    try:
        start, end = int(start), int(end)
        return {'start': start, 'end': end} if 0 <= start <= end else None
    except (TypeError, ValueError):
        return None


def _format(raw, base):
    url = _http_url(raw.get('url'), base)
    mime = raw.get('type', '')
    codec = re.search(r'codecs=["\']([^"\']+)', mime)
    if not url or not codec or not mime.startswith(('video/', 'audio/')):
        return None
    codecs = [part.strip() for part in codec.group(1).split(',')]
    audio = mime.startswith('audio/')
    ext = 'webm' if '/webm' in mime else ('m4a' if audio else 'mp4')
    bandwidth = _number(raw.get('bitrate')) / 1000
    result = {
        'format_id': str(raw.get('itag', '')), 'url': url, 'ext': ext,
        'container': ext + '_dash', 'vcodec': 'none' if audio else codecs[0],
        'acodec': codecs[0] if audio else (codecs[1] if len(codecs) > 1 else 'none'),
        'tbr': bandwidth, 'abr' if audio else 'vbr': bandwidth,
        'http_headers': raw.get('http_headers') or {},
    }
    if audio:
        result.update(asr=int(_number(raw.get('audioSampleRate'), 44100)),
                      audio_channels=int(_number(raw.get('audioChannels'), 2)),
                      language=raw.get('language', ''))
    else:
        size = re.fullmatch(r'(\d+)x(\d+)', raw.get('size', ''))
        result.update(width=int(size[1]) if size else int(_number(raw.get('width'))),
                      height=int(size[2]) if size else int(_number(raw.get('height'))),
                      fps=_number(raw.get('fps'), 30))
    for dest, source in (('initRange', 'init'), ('indexRange', 'index')):
        value = _range(raw.get(source) or raw.get(dest))
        if value:
            result[dest] = value
    return result


def normalize_server_video(info, base):
    formats = [_format(raw, base) for raw in info.get('adaptiveFormats', [])]
    muxed = [_format(raw, base) for raw in info.get('formatStreams', [])]
    subtitles = {}
    for track in info.get('captions', []):
        url = _http_url(track.get('url'), base)
        language = track.get('language_code')
        if url and language:
            subtitles.setdefault(language, []).append(
                {'url': url, 'ext': 'vtt', 'name': track.get('label', language)})
    thumbnails = []
    for image in thumbnail_candidates(info.get('videoThumbnails')):
        if url := _http_url(image['url'], base):
            thumbnails.append(dict(image, url=url))
    return {
        'video_id': info.get('videoId'), 'id': info.get('videoId'),
        'title': info.get('title', ''), 'description': info.get('description', ''),
        'channel': info.get('author', ''), 'channel_id': info.get('authorId'),
        # Original: duration=_number(...) produced float and Kodi rejected VideoStreamDetail.
        'duration': int(_number(info.get('lengthSeconds'))), 'timestamp': info.get('published'),
        'is_live': bool(info.get('liveNow')), 'thumbnails': thumbnails,
        'thumbnail': _http_url(info.get('thumbnail'), base) or select_thumbnail(thumbnails, 'high'),
        'view_count': info.get('viewCount'), 'like_count': info.get('likeCount'),
        'formats': [fmt for fmt in formats if fmt], 'muxed_formats': [fmt for fmt in muxed if fmt],
        'hls_url': _http_url(info.get('hlsUrl'), base),
        'subtitles': subtitles, 'automatic_captions': {},
        '_tubehaus_base': base if info.get('_server_kind') == 'tubehaus' else None,
    }
