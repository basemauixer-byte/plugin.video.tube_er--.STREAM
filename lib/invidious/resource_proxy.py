"""Loopback bridge for account-protected artwork, captions and media.

Kodi sees opaque local resource URLs; authentication stays in the native session.
"""
from collections import OrderedDict
from functools import lru_cache
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import threading
from time import monotonic
from urllib.parse import urljoin, urlsplit

from xbmcgui import Window


_ART_GENERATION = 'TubeEr.ResourceProxy.Generation'
_VIDEO_THUMBNAIL = re.compile(
    r'/vi/[A-Za-z0-9_-]{11}/(?:maxres|maxresdefault|sddefault|hqdefault|mqdefault|default|[0-3])\.jpg'
)
_MISSING_THUMBNAIL_TTL = 300
_MISSING_THUMBNAIL_LIMIT = 512


@lru_cache(maxsize=1)
def _thumbnail_placeholder():
    return (Path(__file__).resolve().parents[2] / 'resources/icons/FANART--DEVELOPMENT.webp').read_bytes()


def _matching_m4a(response, requested_range):
    mime = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
    if mime not in ('audio/mp4', 'audio/x-m4a'):
        return False
    if not requested_range:
        return response.status_code == 200
    if response.status_code != 206:
        return False
    wanted = re.fullmatch(r'bytes=(\d{0,18})-(\d{0,18})', requested_range)
    actual = re.fullmatch(r'bytes (\d{1,18})-(\d{1,18})/(\d{1,18})',
                          response.headers.get('Content-Range', ''))
    if not wanted or not actual or not any(wanted.groups()):
        return False
    first, last, length = map(int, actual.groups())
    start, end = wanted.groups()
    if not 0 <= first <= last < length:
        return False
    if not start:
        return first == max(0, length - int(end)) and last == length - 1
    return first == int(start) and last == min(int(end) if end else length - 1, length - 1)


class ResourceProxy:
    def __init__(self, api, enabled=lambda: True, logger=None):
        from nuttig import getSetting

        self.api, self.enabled = api, enabled
        # Keep the rendition fixed for the lifetime of the issued audio URLs.
        self.fast_audio = getSetting('connect.audio.fast', bool)
        self.logger = logger
        self.resources = {}
        self.audio_headers = OrderedDict()
        self.missing_thumbnails = OrderedDict()
        self.lock = threading.Lock()
        self.token = secrets.token_hex(24)
        proxy = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                proxy.serve(self)
            def do_HEAD(self):
                proxy.serve(self, head=True)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.base = f'http://127.0.0.1:{self.server.server_port}/{self.token}/'
        # Native Kodi music queues use actual HTTP file paths, not delayed plugin resolution.
        from .connect_gateway import AudioRoutes
        self.local_audio = AudioRoutes(self, self.base.rstrip('/').rsplit('/', 1)[0])
        self.thread = threading.Thread(target=self.server.serve_forever, name='TUBEHAUS-resources', daemon=True)
        self.thread.start()
        self.gateway = None
        self.configure_gateway()

    def configure_gateway(self):
        from .connect_gateway import config, Gateway
        try:
            settings = config()
            if self.gateway and self.gateway.settings == settings:
                return
            if self.gateway:
                self.gateway.close()
                self.gateway = None
            if settings:
                self.gateway = Gateway(self, settings)
        except (ValueError, OSError):
            if self.gateway:
                self.gateway.close()
                self.gateway = None
            if self.logger:
                self.logger.warning('TUBEER Yatse gateway configuration failed')

    def url(self, value):
        if not value or not isinstance(value, str) or value.startswith(self.base):
            return value
        target = urljoin(self.api.base + '/', value)
        p, origin = urlsplit(target), urlsplit(self.api.base)
        # TUBEHAUS :: API thumbnails may name the server's internal PUBLIC origin.
        # Fetch only their strict /vi/ asset path through the configured origin;
        # never send this account's credentials to the reported foreign origin.
        # if (p.scheme, p.hostname, p.port) != (origin.scheme, origin.hostname, origin.port):
        #     return value
        if p.username or p.password:
            return value
        if (p.scheme, p.hostname, p.port) != (origin.scheme, origin.hostname, origin.port):
            thumbnail = _VIDEO_THUMBNAIL.fullmatch(p.path)
            if p.scheme not in ('http', 'https') or not thumbnail:
                return value
            target = urljoin(self.api.base + '/', p.path.lstrip('/'))
        key = sha256(target.encode()).hexdigest()
        with self.lock:
            self.resources[key] = target
        return self.base + key

    def original(self, value):
        if isinstance(value, str) and value.startswith(self.base):
            return self.resources.get(value[len(self.base):], value)
        return value

    def rewrite(self, value):
        if isinstance(value, list):
            return [self.rewrite(v) for v in value]
        if isinstance(value, dict):
            return {k: self.url(v) if k in ('url', 'hlsUrl', 'dashUrl', 'playlistThumbnail', 'thumbnail', 'templateUrl') and isinstance(v, str)
                    else self.rewrite(v) for k, v in value.items()}
        return value

    def audio_length(self, path):
        return self._audio_length(path.rsplit('/', 1)[-1])

    def _audio_length(self, key):
        with self.lock:
            cached = self.audio_headers.get(key)
        return cached[1] if cached and cached[0] > monotonic() else None

    def serve(self, handler, head=False, *, audio=False, retry_audio=False, strict_audio=False):
        if handler.path.startswith('/tubeer-audio/'):
            self.local_audio.serve(handler, head)
            return
        prefix = '/' + self.token + '/'
        if not handler.path.startswith(prefix) or not self.enabled():
            handler.send_error(410)
            return
        key = handler.path[len(prefix):]
        with self.lock:
            remote = self.resources.get(key)
            missing_until = self.missing_thumbnails.get(key)
            if missing_until is not None and missing_until <= monotonic():
                del self.missing_thumbnails[key]
                missing_until = None
        if not remote:
            if audio and retry_audio:
                return False
            handler.send_error(404)
            return
        if missing_until is not None and self._serve_thumbnail_placeholder(handler, head):
            return
        return self._serve_remote(handler, head, remote, key, audio=audio, retry_audio=retry_audio,
                                  strict_audio=strict_audio)

    def direct_audio_length(self, identifier):
        return self._audio_length((self.api, identifier))

    def serve_direct_audio(self, handler, head, identifier, on_open):
        # Use the same authenticated origin and redirect policy as other resources.
        # No opaque path registration or format JSON is needed for this request.
        api = self.api
        return self._serve_remote(handler, head, '/latest_version', (api, identifier), audio=True, retry_audio=True,
                                  strict_audio=True, on_open=on_open, api=api, identifier=identifier)

    def _serve_remote(self, handler, head, remote, key, *, audio, retry_audio, strict_audio=False,
                      on_open=None, api=None, identifier=None):
        direct = identifier is not None
        api = self.api if api is None else api
        headers = {'Accept-Encoding': 'identity'}
        if handler.headers.get('Range'):
            headers['Range'] = handler.headers['Range']
        if audio and 'Range' in headers:
            start = re.fullmatch(r'bytes=(\d{1,18})-\d*', headers['Range'])
            length = self._audio_length(key)
            if start and length and int(start[1]) >= length:
                handler.send_response(416)
                handler.send_header('Content-Range', f'bytes */{length}')
                handler.send_header('Content-Length', '0')
                handler.end_headers()
                return True
        headers_sent = False
        try:
            # Server-generated translations can take longer than a media read.
            translated = '/api/p/sub/' in urlsplit(remote).path
            timeout = (3, 120 if translated else 30)
            options = dict(stream=True, headers=headers, timeout=timeout)
            upstream = api.direct_m4a(identifier, **options) if direct else api.request('GET', remote, **options)
            with upstream as response:
                if strict_audio:
                    if self.api is not api or not self.enabled():
                        handler.send_error(410)
                        return True
                    if not _matching_m4a(response, headers.get('Range')):
                        if direct:
                            api.forget_m4a_relay(identifier, response.url)
                        if retry_audio:
                            return False
                        handler.send_error(502)
                        return True
                    if direct and not head:
                        on_open()
                # An expired upstream URL may redirect to a full response. Never
                # present byte zero to Kodi as the requested playback position.
                if audio and 'Range' in headers:
                    wanted = re.fullmatch(r'bytes=(\d{1,18})-\d*', headers['Range'])
                    actual = re.match(r'bytes (\d+)-', response.headers.get('Content-Range', ''))
                    if wanted and int(wanted[1]) and (response.status_code != 206 or not actual
                                                     or int(actual[1]) != int(wanted[1])):
                        if retry_audio:
                            return False
                        handler.send_error(502)
                        return True
                ctype = response.headers.get('Content-Type', 'application/octet-stream')
                is_hls = ('mpegurl' in ctype.lower() or urlsplit(remote).path.endswith('.m3u8'))
                body = None
                if is_hls:
                    raw = bytearray()
                    for chunk in response.iter_content(65536):
                        raw.extend(chunk)
                        if len(raw) > 4 * 1024 * 1024:
                            raise ValueError('HLS manifest too large')
                    lines = []
                    for line in raw.decode('utf-8').splitlines():
                        if line and not line.startswith('#'):
                            line = self.url(urljoin(remote, line))
                        else:
                            line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + self.url(urljoin(remote, m[1])) + '"', line)
                        lines.append(line)
                    body = ('\n'.join(lines) + '\n').encode()
                if audio and ctype.split(';', 1)[0].strip().lower() in ('audio/mp4', 'audio/x-m4a'):
                    length = response.headers.get('Content-Length', '')
                    if response.status_code == 206:
                        length = response.headers.get('Content-Range', '').partition('/')[2]
                    if (length.isdecimal() and int(length) > 0 and
                            (response.status_code == 206 or response.headers.get('Accept-Ranges') == 'bytes')):
                        with self.lock:
                            self.audio_headers[key] = (monotonic() + 180, int(length))
                            if len(self.audio_headers) > 32:
                                self.audio_headers.popitem(last=False)
                handler.send_response(response.status_code)
                for key in ('Content-Type', 'Content-Range', 'Accept-Ranges', 'Cache-Control'):
                    if key in response.headers:
                        handler.send_header(key, response.headers[key])
                if body is not None:
                    handler.send_header('Content-Length', str(len(body)))
                else:
                    for key in ('Content-Length', 'Content-Encoding'):
                        if key in response.headers:
                            handler.send_header(key, response.headers[key])
                handler.end_headers()
                headers_sent = True
                if not head:
                    if body is not None:
                        handler.wfile.write(body)
                    else:
                        # Forward the opening bytes as they arrive. Kodi can
                        # read several boxes before the decoder can start.
                        if audio:
                            read_available = getattr(response.raw, 'read1', None)
                            remaining = 65536 if read_available is not None else 8192
                            read_available = read_available or response.raw.read
                            while remaining:
                                part = read_available(min(8192, remaining), decode_content=False)
                                if not part:
                                    break
                                handler.wfile.write(part)
                                started = getattr(handler, 'tubeer_audio_started', None)
                                if self.logger and started is not None:
                                    handler.tubeer_audio_started = None
                                    from xbmc import LOGDEBUG, log
                                    route = 'loopback' if handler.server is self.server else 'gateway'
                                    mode = 'M4A direct' if direct else 'format resolver'
                                    elapsed = round((monotonic() - started) * 1000)
                                    log(f'TUBE.ER Connect first bytes: {elapsed} ms ({route}, {mode})', LOGDEBUG)
                                remaining -= len(part)
                        for chunk in response.raw.stream(65536, decode_content=False):
                            handler.wfile.write(chunk)
                return True
        except (BrokenPipeError, ConnectionResetError):
            return True
        except Exception as error:
            # Preserve the upstream status; a local 502 used to hide even 403/404.
            status = getattr(error, 'status', None) or getattr(error, 'code', None)
            if not status:
                status = getattr(getattr(error, 'response', None), 'status_code', None)
            if not isinstance(status, int) or not 400 <= status <= 599:
                status = 502
            if not headers_sent and (direct or (audio and retry_audio and status in (403, 404, 410, 502, 503, 504))):
                # The gateway may refresh the upstream link once, before writing any bytes.
                return False
            path = urlsplit(remote).path
            thumbnail = _VIDEO_THUMBNAIL.fullmatch(path.removeprefix(urlsplit(self.api.base).path))
            if not headers_sent and status == 404 and thumbnail and self._serve_thumbnail_placeholder(handler, head):
                with self.lock:
                    self.missing_thumbnails[key] = monotonic() + _MISSING_THUMBNAIL_TTL
                    self.missing_thumbnails.move_to_end(key)
                    if len(self.missing_thumbnails) > _MISSING_THUMBNAIL_LIMIT:
                        self.missing_thumbnails.popitem(last=False)
                return
            if self.logger:
                kind = ('translated captions' if '/api/p/sub/' in path else
                        'captions' if '/captions/' in path else
                        'media' if 'videoplayback' in path else
                        'video thumbnail' if thumbnail else
                        'music artwork' if path.endswith('/api/p/yt/music/img') else 'resource')
                self.logger.warning(f'TUBEHAUS {kind} FAILED (HTTP {status}, {type(error).__name__})')
            handler.close_connection = True
            if not headers_sent:
                try:
                    handler.send_error(status)
                except OSError:
                    pass

    @staticmethod
    def _serve_thumbnail_placeholder(handler, head):
        try:
            body = _thumbnail_placeholder()
        except OSError:
            return False
        try:
            handler.send_response(200)
            handler.send_header('Content-Type', 'image/webp')
            handler.send_header('Content-Length', str(len(body)))
            # A temporary placeholder should not replace the real image in HTTP caches.
            handler.send_header('Cache-Control', 'no-store')
            handler.end_headers()
            if not head:
                handler.wfile.write(body)
        except OSError:
            handler.close_connection = True
        return True

    def close(self):
        self.enabled = lambda: False
        if self.gateway:
            self.gateway.close()
            self.gateway = None
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.resources.clear()


_active = None


def _publish_art_generation(proxy, *, active):
    # Cache validation is optional during Kodi shutdown. Proxy cleanup and
    # playback must still work if the Home window has already been removed.
    try:
        window = Window(10000)
        generation = sha256(proxy.base.encode()).hexdigest()
        if active:
            window.setProperty(_ART_GENERATION, generation)
        elif window.getProperty(_ART_GENERATION) == generation:
            window.clearProperty(_ART_GENERATION)
    except RuntimeError:
        pass


def configure(api, enabled=lambda: True, logger=None, reuse=False):
    global _active
    # Reuse is explicitly authorized by the caller only for the same backend/account.
    # Keep URLs already handed to Kodi valid when non-account settings change.
    if reuse and _active is not None and api is not None and _active.api.base == api.base:
        _active.api, _active.enabled, _active.logger = api, enabled, logger
        _active.configure_gateway()
        return
    if _active is not None:
        _publish_art_generation(_active, active=False)
        _active.close()
    _active = ResourceProxy(api, enabled, logger=logger) if api is not None else None
    if _active is not None:
        # Expose a digested identity for cache validation, without publishing
        # the relay's resource access token itself.
        _publish_art_generation(_active, active=True)


def stop():
    configure(None)


def media_url(value):
    return _active.url(value) if _active else value


def media_data(value):
    return _active.rewrite(value) if _active else value


def original_data(value):
    if isinstance(value, dict):
        return {k: original_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [original_data(v) for v in value]
    return _active.original(value) if _active else value


def connect_urls(ids, offset=0, local=False, alternate=False, via_loopback=False):
    if _active and _active.enabled():
        if via_loopback:
            return _active.local_audio.urls(ids, offset)
        if _active.gateway:
            base = _active.gateway.settings[3] if alternate else None
            if alternate and not base:
                return []
            return _active.gateway.urls(ids, offset, base=base)
        if (local or _active.fast_audio) and not alternate:
            return _active.local_audio.urls(ids, offset)
    return []


def playing_audio_id(uri):
    proxy = _active
    if not proxy or not uri:
        return None
    gateway = proxy.gateway
    return (gateway.opened_id(uri) if gateway else None) or proxy.local_audio.opened_id(uri)


def playing_audio_metadata(uri):
    proxy = _active
    if proxy and uri:
        for routes in (proxy.gateway, proxy.local_audio):
            identifier = routes.opened_id(uri) if routes else None
            if routes and identifier:
                with routes._lock:
                    return routes.metadata.get(identifier)
    return None


def prefetch_audio(uri):
    proxy = _active
    if not proxy or not proxy.enabled():
        return False
    return any(route.prefetch(uri) for route in (proxy.gateway, proxy.local_audio) if route)


def queue_identifier():
    """Validate queued signatures without treating a listing as playback."""
    proxy = _active
    if not proxy or not proxy.enabled():
        return None
    gateway = proxy.gateway
    def identify(uri):
        return (gateway.signed_id(uri) if gateway else None) or proxy.local_audio.signed_id(uri)
    return identify
