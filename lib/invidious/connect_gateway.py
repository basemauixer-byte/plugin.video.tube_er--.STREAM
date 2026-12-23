"""Opt-in Yatse audio gateway. Only expiring, per-track HMAC capabilities."""
import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .connect_audio import artist_mbids, select_audio

ID = re.compile(r'[A-Za-z0-9_-]{11}')
PATH = re.compile(r'/tubeer-audio/(\d{5})/(\d{10})/([a-f0-9]{64})/([A-Za-z0-9_-]{11})\.m4a')
TTL = 86400


# Restrict plaintext to RFC1918 IPv4 and loopback; is_private alone also
# includes several reserved/documentation networks on newer Python versions.
PRIVATE_NETS = tuple(ipaddress.IPv4Network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8'))


def private_ipv4(value):
    addr = ipaddress.IPv4Address(value)
    if not any(addr in network for network in PRIVATE_NETS):
        raise ValueError('Use loopback or a specific RFC1918 LAN address')
    return addr


def origin(value, bind, port):
    value = value.strip().rstrip('/')
    u = urlsplit(value)
    if (u.scheme not in ('http', 'https') or not u.hostname or u.username is not None
            or u.password is not None or u.path or u.query or u.fragment
            or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value):
        raise ValueError('Gateway needs a dedicated HTTP(S) origin')
    actual_port = u.port  # validates malformed/out-of-range explicit ports
    if actual_port == 0:
        raise ValueError('Invalid origin port')
    if u.scheme == 'http' and (private_ipv4(u.hostname) != ipaddress.IPv4Address(bind)
                               or (actual_port or 80) != port):
        raise ValueError('HTTP origin must match private bind address and gateway port')
    return value


def config():
    from nuttig import getSetting
    if not getSetting('connect.gateway.enabled', bool):
        return None
    bind = str(private_ipv4(getSetting('connect.gateway.bind') or '127.0.0.1'))
    port = int(getSetting('connect.gateway.port') or 18765)
    if not 1024 <= port <= 65535:
        raise ValueError('Invalid gateway port')
    base = origin(getSetting('connect.gateway.url'), bind, port)
    alternative = getSetting('connect.gateway.alternate').strip()
    if alternative:
        alternative = origin(alternative, bind, port)
        if urlsplit(alternative).scheme == urlsplit(base).scheme:
            raise ValueError('Use one HTTP and one HTTPS origin')
    return base, bind, port, alternative


def _head_range(value, length):
    """A single HTTP byte range from a confirmed representation length."""
    match = re.fullmatch(r'bytes=(\d{0,18})-(\d{0,18})', value)
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if not first:
        suffix = int(last)
        if not suffix:
            return 416, f'bytes */{length}', 0
        lo, hi = max(0, length - suffix), length - 1
    else:
        lo, hi = int(first), min(int(last) if last else length - 1, length - 1)
        if last and int(last) < lo:
            return None
        if lo >= length:
            return 416, f'bytes */{length}', 0
    return 206, f'bytes {lo}-{hi}/{length}', hi - lo + 1


class AudioRoutes:
    """Signed lazy M4A routes; can also share the existing loopback listener."""
    def __init__(self, proxy, base):
        self.proxy, self.base = proxy, base
        self.key = secrets.token_bytes(32)
        self.slots = threading.BoundedSemaphore(4)
        self.probes = threading.BoundedSemaphore(2)
        self._warming = threading.BoundedSemaphore(1)

        # A player can probe, open and seek the same file within seconds.
        self._lock = threading.Lock()
        self._resolved = {}
        self._opened: dict[str, float] = {}
        self.metadata = {}
        self.alternate = None

    def prefetch(self, uri):
        """Resolve only the next signed track. No media read or playback event."""
        identifier = self.signed_id(uri)
        if not identifier or not self.proxy.enabled():
            return False
        api = self.proxy.api
        with self._lock:
            saved = self._resolved.get((id(api), identifier, False))
            if saved and saved[0] > time.monotonic() + 60:
                return True
        if not self._warming.acquire(False):
            return False

        def warm():
            try:
                if self.proxy.enabled() and self.proxy.api is api:
                    if self.proxy.fast_audio:
                        api.warm_m4a(identifier)
                    else:
                        self._audio_path(identifier)
            except Exception:
                # A normal request retries a failed speculative lookup.
                pass
            finally:
                self._warming.release()
        try:
            threading.Thread(target=warm, daemon=True, name='TubeER-next').start()
        except RuntimeError:
            self._warming.release()
            return False
        return True

    def _audio_path(self, identifier, *, itag140=False):
        # Keep only an opaque proxy path. Authorization is checked on every
        # request before this lookup, even for simultaneous HEAD and GET.
        api = self.proxy.api
        key = (id(api), identifier, itag140)
        now = time.monotonic()
        with self._lock:
            expired = [k for k, (end, _) in self._resolved.items() if end <= now]
            for k in expired:
                del self._resolved[k]
            saved = self._resolved.get(key)
            future = saved[1] if saved else Future()
            if not saved:
                if len(self._resolved) >= 16:
                    del self._resolved[next(iter(self._resolved))]
                self._resolved[key] = (now + 180, future)
        if saved:
            return saved[1].result(timeout=18)
        try:
            with api.request('GET', '/api/v1/videos/' + identifier,
                             params={'local': 'true'}, timeout=(3, 15)) as response:
                data = response.json()
            if self.proxy.api is not api or not self.proxy.enabled():
                future.set_result(None)
                return None
            # Only register MP4 audio candidates, not every video and thumbnail.
            audio = [v for v in data.get('adaptiveFormats') or [] if isinstance(v, dict)
                     and str(v.get('type') or v.get('mimeType') or '').lower().startswith('audio/mp4')
                     and (not itag140 or str(v.get('itag')) == '140')]
            result = select_audio(dict(data, adaptiveFormats=self.proxy.rewrite(audio)), mp4_only=True)
            path = urlsplit(result['url']).path if result and result['url'].startswith(self.proxy.base) else None
            if path and result:
                with self._lock:
                    tracks = data.get('music') or data.get('musicTracks')
                    track = tracks[0] if isinstance(tracks, list) and len(tracks) == 1 and isinstance(tracks[0], dict) else {}
                    self.metadata[identifier] = {
                        'id': identifier, 'title': result['title'], 'artist': str(track.get('artist') or result['artist'])[:200],
                        'musicbrainzartistid': artist_mbids(track if track.get('artist') else data),
                        'music_artist': bool(track.get('artist')),
                        'album': str(track.get('album') or data.get('album') or '')[:300],
                        'albumArtist': str(track.get('albumArtist') or '')[:200],
                        'year': str(track.get('year') or data.get('releaseYear') or '')[:4],
                        'genre': str(track.get('genre') or '')[:100], 'len': result['duration']}
                    if len(self.metadata) > 64:
                        del self.metadata[next(iter(self.metadata))]
            future.set_result(path)
            return path
        except Exception as error:
            future.set_exception(error)
            raise
        finally:
            if future.exception() or not future.result():
                with self._lock:
                    if self._resolved.get(key, (0, None))[1] is future:
                        self._resolved.pop(key, None)

    def sign(self, ordinal, expiry, identifier):
        return hmac.new(self.key, f'{ordinal}/{expiry}/{identifier}'.encode(), hashlib.sha256).hexdigest()

    def urls(self, identifiers, offset=0, base=None):
        expires = str(int(time.time()) + TTL)
        if not self.proxy.enabled():
            return []
        return [f'{base or self.base}/tubeer-audio/{i:05d}/{expires}/{self.sign(f"{i:05d}", expires, identifier)}/{identifier}.m4a'
                for i, identifier in enumerate(identifiers, offset)]

    def signed_id(self, uri):
        origins = (self.base, self.alternate)
        if not any(base and uri.startswith(base + '/') for base in origins):
            return None
        match = PATH.fullmatch(urlsplit(uri).path)
        if not match:
            return None
        ordinal, expiry, signature, identifier = match.groups()
        if not hmac.compare_digest(signature, self.sign(ordinal, expiry, identifier)):
            return None
        return identifier if int(time.time()) <= int(expiry) else None

    def opened_id(self, uri):
        identifier = self.signed_id(uri)
        if not identifier or not self.proxy.enabled():
            return None
        with self._lock:
            if time.monotonic() - self._opened.get(identifier, float('-inf')) < 300:
                return identifier
        return None

    def _mark_opened(self, identifier):
        with self._lock:
            self._opened[identifier] = time.monotonic()
            if len(self._opened) > 32:
                del self._opened[min(self._opened, key=self._opened.__getitem__)]

    def _failure(self, handler, head, status):
        if self.proxy.logger:
            method = 'HEAD' if head else 'GET'
            self.proxy.logger.warning(f'TUBEER Connect {method} HTTP {status}')
        handler.send_error(status)

    def serve(self, handler, head):
        m = PATH.fullmatch(handler.path)
        if not m or not self.proxy.enabled():
            self._failure(handler, head, 404); return
        ordinal, expiry, signature, identifier = m.groups()
        now = int(time.time())
        if not now <= int(expiry) <= now + TTL or not hmac.compare_digest(signature, self.sign(ordinal, expiry, identifier)):
            self._failure(handler, head, 403); return
        fast = self.proxy.fast_audio
        if head:
            # Kodi/Yatse stat the same audio before opening it on the target.
            # Only answer Range locally when the exact rendition size is known.
            length = self.proxy.direct_audio_length(identifier) if fast else None
            if length is None:
                with self._lock:
                    cached = self._resolved.get((id(self.proxy.api), identifier, fast))
                if cached and cached[0] > time.monotonic() and cached[1].done() and not cached[1].exception():
                    path = cached[1].result()
                    if path:
                        length = self.proxy.audio_length(path)
            byte_range = handler.headers.get('Range')
            result = _head_range(byte_range, length) if byte_range and length else None
            if result or not byte_range:
                status, content_range, size = result if result else (200, None, length)
                handler.send_response(status)
                handler.send_header('Content-Type', 'audio/mp4')
                handler.send_header('Accept-Ranges', 'bytes')
                if content_range:
                    handler.send_header('Content-Range', content_range)
                if size is not None:
                    handler.send_header('Content-Length', str(size))
                handler.end_headers()
                return
        if not head:
            handler.tubeer_audio_started = time.monotonic()
        # Kodi's Stat/HEAD must not compete with simultaneous mobile GETs.
        slots = self.probes if head else self.slots
        if not slots.acquire(timeout=1.5):
            self._failure(handler, head, 503); return
        try:
            if fast and self.proxy.serve_direct_audio(handler, head, identifier, lambda: self._mark_opened(identifier)):
                return
            for attempt in range(2):
                # A seek can take the fallback path after starting on latest_version.
                # Keep the rendition identical; never substitute another itag mid-file.
                path = self._audio_path(identifier, itag140=fast)
                if not path or not self.proxy.enabled():
                    self._failure(handler, head, 404); return
                if not head:
                    self._mark_opened(identifier)
                handler.path = path
                result = self.proxy.serve(handler, head=head, audio=True, retry_audio=attempt == 0, strict_audio=fast)
                if result:
                    return
                with self._lock:
                    key = (id(self.proxy.api), identifier, fast)
                    cached = self._resolved.get(key)
                    if cached and cached[1].done() and not cached[1].exception() and cached[1].result() == path:
                        self._resolved.pop(key, None)
                if result is not False:
                    return
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001 - never expose upstream messages or URLs
            self._failure(handler, head, 502)
        finally:
            slots.release()


class Gateway(AudioRoutes):
    def __init__(self, proxy, settings):
        super().__init__(proxy, settings[0])
        self.settings = settings
        self.alternate = settings[3]
        gateway = self
        class Handler(BaseHTTPRequestHandler):
            # Yatse can reuse the connection for HEAD, open and seek. For
            # unframed bodies the connection still provides the end of file.
            protocol_version = 'HTTP/1.1'
            timeout = 8

            def log_message(self, *args):
                pass

            def send_response(self, code, message=None):
                self._framed = self.command == 'HEAD'
                super().send_response(code, message)

            def send_header(self, keyword, value):
                if keyword.lower() == 'content-length':
                    self._framed = True
                super().send_header(keyword, value)

            def end_headers(self):
                if not self._framed and not self.close_connection:
                    self.send_header('Connection', 'close')
                super().end_headers()

            def do_GET(self):
                gateway.serve(self, False)

            def do_HEAD(self):
                gateway.serve(self, True)
        self.server = ThreadingHTTPServer(settings[1:3], Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='TUBEER-Yatse', daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
