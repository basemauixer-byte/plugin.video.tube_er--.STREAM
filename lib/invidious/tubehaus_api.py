"""TubeHaus native HTTP API. Cookies never cross the configured server origin."""
import threading
from collections import OrderedDict
import json
import os
from hashlib import sha256
from tempfile import NamedTemporaryFile
from time import time
import re
from time import monotonic
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from .backend import clean_url


class TubeHausError(requests.RequestException):
    # TUBEHAUS :: Unified visible error branding.
    # def __init__(self, status=0, message='TUBEHAUS request failed'):
    def __init__(self, status=0, message='ZMRD|HAUS request failed'):
        self.status = status
        super().__init__(f'{message} (HTTP {status})')


class TubeHausAPI:
    def __init__(self, base, username='', password='', *, timeout=15, proxies=None):
        self.base = clean_url(base)
        self.username = username
        self._password = password
        self.timeout = timeout
        self.proxies = proxies
        self.session = requests.Session()
        self.session.headers.update({'Accept': 'application/json', 'Origin': self.origin})
        self._read_cache = None
        self._read_ttl = 0
        self._read_lock = threading.RLock()
        self._read_generation = 0
        self._music_generation = 0
        self._cap_lock = threading.Lock()
        self._cap_expiry = 0.0
        self._capabilities = {}
        self._read_current = lambda: True
        self._authenticated = False
        self._auth_lock = threading.RLock()
        self._auth_generation = 0
        self._m4a_lock = threading.Lock()
        self._m4a_relays = OrderedDict()
        self._m4a_redirect_seen = False
        # TUBEHAUS :: Per-account bounded title cache, separate from saved playlist data.
        self._playlist_title_cache = {}
        self._playlist_title_lock = threading.Lock()
        self._playlist_title_enabled = True
        self._playlist_title_generation = 0

    @property
    def origin(self):
        p = urlsplit(self.base)
        return f'{p.scheme}://{p.netloc}'

    def close(self):
        with self._m4a_lock:
            self._m4a_relays.clear()
            self._m4a_redirect_seen = False
        self.session.close()
        self.session.cookies.clear()
        self._authenticated = False
        self._reset_playlist_titles()

    def _reset_playlist_titles(self, enabled=None):
        with self._playlist_title_lock:
            self._playlist_title_generation += 1
            self._playlist_title_cache.clear()
            if enabled is not None:
                self._playlist_title_enabled = bool(enabled)

    def _url(self, path):
        url = path if urlsplit(path).scheme else self.base + '/' + path.lstrip('/')
        p, base = urlsplit(url), urlsplit(self.base)
        if (p.scheme, p.hostname, p.port) != (base.scheme, base.hostname, base.port) or p.username or p.password:
            raise TubeHausError(0, 'Refused a request outside the selected server')
        if base.path and not (p.path == base.path or p.path.startswith(base.path + '/')):
            raise TubeHausError(0, 'Refused a request outside the selected server path')
        return url

    def _assert_current(self):
        with self._read_lock:
            current = self._read_current
        if not current():
            raise TubeHausError(0, 'Selected server account changed')

    def _send(self, method, path, *, media_redirect=False, **kwargs):
        self._assert_current()
        kwargs['allow_redirects'] = False
        kwargs.setdefault('timeout', self.timeout)
        kwargs.setdefault('proxies', self.proxies)
        try:
            response = self.session.request(method, self._url(path), **kwargs)
        except requests.RequestException:
            # TUBEHAUS :: Unified visible error branding.
            # raise TubeHausError(0, 'TUBEHAUS connection failed') from None
            raise TubeHausError(0, 'ZMRD|HAUS connection failed') from None
        if media_redirect and response.status_code in (301, 302, 303, 307, 308):
            return response
        if not 200 <= response.status_code < 300:
            code = response.status_code
            response.close()
            raise TubeHausError(code)
        return response

    def login(self):
        with self._auth_lock:
            self.session.cookies.clear()
            self._authenticated = False
            if not (self.username and self._password):
                # TUBEHAUS :: Unified visible error branding.
                # raise TubeHausError(401, 'Configure TUBEHAUS username and password')
                raise TubeHausError(401, 'Configure ZMRD|HAUS username and password')
            try:
                with self._send('POST', '/api/p/auth/login', json={'username': self.username, 'password': self._password}) as response:
                    self._decode(response)
                self._assert_current()
            except TubeHausError:
                self.session.cookies.clear()
                raise
            if not self.session.cookies:
                # TUBEHAUS :: Unified visible error branding.
                # raise TubeHausError(401, 'TUBEHAUS did not issue a session cookie')
                raise TubeHausError(401, 'ZMRD|HAUS did not issue a session cookie')
            if urlsplit(self.base).scheme == 'http' and any(c.secure for c in self.session.cookies):
                self.session.cookies.clear()
                # TUBEHAUS :: Unified visible error branding.
                # raise TubeHausError(401, 'This TUBEHAUS session requires HTTPS; configure the HTTPS server URL')
                raise TubeHausError(401, 'This ZMRD|HAUS session requires HTTPS; configure the HTTPS server URL')
            self._authenticated = True
            self._auth_generation += 1
        return True

    def request(self, method, path, **kwargs):
        # Validate *before* logging in, including calls to absolute public API URLs.
        self._url(path)
        self._assert_current()
        with self._auth_lock:
            if self.username and self._password and not self._authenticated:
                self.login()
            generation = self._auth_generation
        try:
            return self._send(method, path, **kwargs)
        except TubeHausError as error:
            if error.status == 401:
                # Only read-only requests can be replayed after renewing a session.
                retry_read = method.upper() == 'GET' and self.username and self._password
                with self._auth_lock:
                    # Another request may already have renewed this session.
                    # A late 401 must not clear its cookies or log in again.
                    if generation == self._auth_generation:
                        self._authenticated = False
                        self.session.cookies.clear()
                    if retry_read and not self._authenticated:
                        self.login()
                if retry_read:
                    return self._send(method, path, **kwargs)
            elif (error.status == 502 and method.upper() == 'GET'
                  and urlsplit(path).path.endswith('/api/v1/search')):
                return self._send(method, path, **kwargs)
            raise

    def _latest_m4a(self, identifier, **kwargs):
        if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', identifier):
            raise ValueError('Invalid audio identifier')
        response = self.request('GET', '/latest_version',
                                params={'id': identifier, 'itag': '140', 'local': 'true'},
                                media_redirect=True, **kwargs)
        if 200 <= response.status_code < 300:
            return None, response

        with response:
            # Never send cookies beyond the selected origin/path or follow a chain.
            target = self._url(urljoin(response.url, response.headers.get('Location', '')))
            base_path = urlsplit(self.base).path
            relay = urlsplit(target)
            if relay.path == base_path + '/companion/sabr':
                query = parse_qs(relay.query)
                if query.get('v') != [identifier] or query.get('itag') != ['140']:
                    raise TubeHausError(502, 'Unexpected SABR audio redirect')
            elif relay.path not in (base_path + '/videoplayback', base_path + '/companion/videoplayback'):
                raise TubeHausError(502, 'Unsupported audio redirect')
        return target, None

    def _cached_m4a_relay(self, identifier):
        with self._m4a_lock:
            entry = self._m4a_relays.get(identifier)
            if entry is not None:
                if entry[0] > monotonic():
                    return entry[1]
                self._m4a_relays.pop(identifier)
        return None

    def _remember_m4a_relay(self, identifier, target):
        with self._m4a_lock:
            self._m4a_redirect_seen = True
            self._m4a_relays[identifier] = (monotonic() + 60, target)
            self._m4a_relays.move_to_end(identifier)
            if len(self._m4a_relays) > 32:
                self._m4a_relays.popitem(last=False)

    def forget_m4a_relay(self, identifier, target):
        with self._m4a_lock:
            entry = self._m4a_relays.get(identifier)
            if entry is not None and entry[1] == target:
                del self._m4a_relays[identifier]

    def warm_m4a(self, identifier):
        # Skip speculation on servers that answer with a body instead of a relay.
        with self._m4a_lock:
            redirects = self._m4a_redirect_seen
        if not redirects or self._cached_m4a_relay(identifier):
            return
        target, response = self._latest_m4a(identifier, stream=True, timeout=(2, 4))
        if response is not None:
            response.close()
        elif target:
            self._remember_m4a_relay(identifier, target)

    def direct_m4a(self, identifier, **kwargs):
        self._assert_current()
        target = self._cached_m4a_relay(identifier)
        if target:
            try:
                return self.request('GET', target, **kwargs)
            except TubeHausError as error:
                self.forget_m4a_relay(identifier, target)
                if error.status not in (403, 404, 410):
                    raise
        target, response = self._latest_m4a(identifier, **kwargs)
        if response is not None:
            return response
        response = self.request('GET', target, **kwargs)
        self._remember_m4a_relay(identifier, target)
        return response

    @staticmethod
    def _decode(response):
        try:
            data = response.json()
        except ValueError:
            # TUBEHAUS :: Unified visible error branding.
            # raise TubeHausError(response.status_code, 'TUBEHAUS returned invalid JSON') from None
            raise TubeHausError(response.status_code, 'ZMRD|HAUS returned invalid JSON') from None
        if isinstance(data, dict) and data.get('error'):
            # TUBEHAUS :: Unified visible error branding.
            # raise TubeHausError(response.status_code, 'TUBEHAUS rejected the operation')
            raise TubeHausError(response.status_code, 'ZMRD|HAUS rejected the operation')
        return data

    def configure_cache(self, cache, ttl_seconds=300, *, is_current=None, title_cache_enabled=True):
        """Account-scoped persistent metadata cache; never cache streams or sessions."""
        with self._read_lock:
            self._read_generation += 1
            self._read_cache = cache
            self._read_ttl = max(0, min(3600, int(ttl_seconds)))
            if is_current is not None:
                self._read_current = is_current
            self._reset_playlist_titles(enabled=title_cache_enabled)

    def clear_read_cache(self, clear_all=None, *, clear_titles=False):
        with self._read_lock:
            self._read_generation += 1
            if clear_titles or clear_all is not None:
                self._reset_playlist_titles()
            if clear_all is not None:
                clear_all()
            elif self._read_cache is not None:
                self._read_cache.clear(prefix='tubehaus_read_')

    _READ_FIELDS = {'/api/p/yt/lib': ('playlists', dict), '/api/p/yt/pl': ('items', list),
                  '/api/p/yt/feed': ('items', list), '/api/p/yt/topic': ('shelves', list),
                  '/api/p/yt/mstate': ('recent', list), '/api/p/yt/music/mix': ('songs', list),
                  '/api/p/yt/music/search': ('songs', list), '/api/p/yt/music/album': ('songs', list),
                  '/api/p/yt/music/artist': ('shelves', list), '/api/p/yt/music/lyrics': ('lines', list)}

    @staticmethod
    def _valid_video_rows(rows, allow_unavailable=False):
        if not isinstance(rows, list):
            return False
        for row in rows:
            if isinstance(row, str):
                if row or allow_unavailable:
                    continue  # video() also supports legacy ID-only entries.
                return False
            if not isinstance(row, dict):
                return False
            identifier = row.get('id') or row.get('videoId', '')
            if not isinstance(identifier, str) or (not identifier and not allow_unavailable):
                return False
            if row.get('error') and (identifier or not allow_unavailable):
                return False
        return True

    @staticmethod
    def _valid_library_map(rows, section):
        if not isinstance(rows, dict):
            return False
        for identifier, metadata in rows.items():
            if (not isinstance(identifier, str) or not identifier
                    or not isinstance(metadata, dict) or metadata.get('error')):
                return False
            if section == 'playlists' and metadata.get('first') and not isinstance(metadata['first'], str):
                return False
        return True

    @staticmethod
    def _valid_music_rows(rows):
        if not isinstance(rows, list):
            return False
        return all(isinstance(row, dict) and not row.get('error')
                   and isinstance(row.get('id'), str) and bool(row['id'])
                   and all(row.get(key) is None or isinstance(row[key], str)
                           for key in ('title', 'artist', 'artistId', 'art', 'kind'))
                   for row in rows)

    @staticmethod
    def _valid_shelves(shelves, *, music=False):
        if not isinstance(shelves, list):
            return False
        for shelf in shelves:
            if (not isinstance(shelf, dict) or shelf.get('error')
                    or (shelf.get('title') is not None and not isinstance(shelf['title'], str))
                    or not isinstance(shelf.get('items', []), list)):
                return False
            for item in shelf.get('items', []):
                if not isinstance(item, dict) or item.get('error'):
                    return False
                if music:
                    if item.get('kind') in ('album', 'artist') and not TubeHausAPI._valid_music_rows([item]):
                        return False
                else:
                    if item.get('title') is not None and not isinstance(item['title'], str):
                        return False
                    key = ('playlistId' if item.get('type') == 'playlist' else
                           'videoId' if item.get('type') == 'video' or item.get('videoId') else None)
                    if key is not None and (not isinstance(item.get(key), str) or not item[key]):
                        return False
        return True

    @staticmethod
    def _cacheable_read(path, data):
        if not isinstance(data, dict) or data.get('error'):
            return False

        field, kind = TubeHausAPI._READ_FIELDS.get(path, ('', type(None)))
        if not field or not isinstance(data.get(field), kind):
            return False
        if path == '/api/p/yt/mstate':
            return all(TubeHausAPI._valid_music_rows(data.get(key)) for key in ('recent', 'likes'))
        if path == '/api/p/yt/music/mix':
            return bool(data['songs']) and TubeHausAPI._valid_music_rows(data['songs'])
        if path in ('/api/p/yt/music/search', '/api/p/yt/music/album', '/api/p/yt/music/artist'):
            if not TubeHausAPI._valid_music_rows(data.get('songs', [])):
                return False
            if path.endswith('/search'):
                return all(TubeHausAPI._valid_music_rows(data.get(key, [])) for key in ('artists', 'albums'))
            if path.endswith('/artist'):
                return TubeHausAPI._valid_shelves(data['shelves'], music=True)
            return True
        if path == '/api/p/yt/topic':
            return TubeHausAPI._valid_shelves(data['shelves'])
        if path == '/api/p/yt/music/lyrics':
            # The dialog consumes text only; timestamps and future metadata stay opaque.
            return all(isinstance(line, (list, tuple)) and len(line) == 2 and isinstance(line[1], str)
                       for line in data['lines'])
        if path == '/api/p/yt/feed':
            return TubeHausAPI._valid_video_rows(data[field])
        if path == '/api/p/yt/pl':
            return TubeHausAPI._valid_video_rows(data[field], allow_unavailable=True)
        if path == '/api/p/yt/lib':
            return (all(TubeHausAPI._valid_library_map(data.get(section, {}), section)
                        for section in ('playlists', 'subs'))
                    and all(TubeHausAPI._valid_video_rows(data.get(section, []), allow_unavailable=True)
                            for section in ('likes', 'wl', 'dislikes')))
        return True

    @staticmethod
    def _read_lifetime(path, data, ttl):
        # An asynchronous server refresh may return a usable interim snapshot.
        # Share it briefly, then let reopening the feed see the completed result.
        if path == '/api/p/yt/mstate':
            return min(ttl, 30)
        if path == '/api/p/yt/lib':
            return min(ttl, 60)
        if path == '/api/p/yt/music/mix':
            return min(ttl, 300)
        return min(ttl, 5) if path == '/api/p/yt/feed' and data.get('updating') is True else ttl

    def get(self, path, params=None, *, refresh=False):
        # Whitelist metadata endpoints only. In particular, video, media, captions,
        # playback positions, cast polling and unseeded mixes always stay live.
        eligible = path in self._READ_FIELDS
        if path == '/api/p/yt/music/mix':
            seed = (params or {}).get('v')
            eligible = isinstance(seed, str) and bool(seed) and params.get('list') == 'RDAMVM' + seed
        with self._read_lock:
            current = self._read_current
            if not current():
                raise TubeHausError(0, 'Selected server account changed')
            cache = self._read_cache if eligible and self._read_ttl else None
            if cache is not None and refresh:
                # Prevent an earlier in-flight read from replacing the refreshed value.
                self._read_generation += 1
            generation, ttl = self._read_generation, self._read_ttl
            music_generation = self._music_generation
            if cache is not None:
                key = 'tubehaus_read_' + sha256(json.dumps(
                    [path, params or {}], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                saved = None if refresh else cache.get(key)
                valid = (isinstance(saved, dict) and isinstance(saved.get('saved_at'), (int, float))
                        and self._cacheable_read(path, saved.get('data'))
                        and 0 <= time() - saved['saved_at'] < self._read_lifetime(path, saved['data'], ttl))
                if not current():
                    raise TubeHausError(0, 'Selected server account changed')
                if valid:
                    return saved['data']
        # Do not hold the lock during network I/O; unrelated calls can proceed.
        request_params = params
        if refresh and path in ('/api/p/yt/topic', '/api/p/yt/music/mix'):
            request_params = dict(params or {}, refresh='1')
        with self.request('GET', path, params=request_params) as response:
            data = self._decode(response)
        if not current():
            raise TubeHausError(0, 'Selected server account changed')
        if cache is not None and self._cacheable_read(path, data):
            with self._read_lock:
                # A write, explicit refresh, or settings change supersedes this read.
                if (generation == self._read_generation and
                        (path != '/api/p/yt/mstate' or music_generation == self._music_generation)):
                    cache.set(key, {'saved_at': time(), 'data': data},
                              custom_ttl=self._read_lifetime(path, data, ttl))
        if not current():
            raise TubeHausError(0, 'Selected server account changed')
        return data

    def post(self, path, body):
        with self.request('POST', path, json=body) as response:
            data = self._decode(response)
        if path == '/api/p/yt/mstate':
            # Update only music state, without evicting charts or title metadata.
            with self._read_lock:
                self._music_generation += 1
                if self._read_cache is not None and self._read_ttl and self._read_current():
                    key = 'tubehaus_read_' + sha256(json.dumps(
                        [path, {}], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                    self._read_cache.clear(prefix=key)
                    if self._cacheable_read(path, data):
                        self._read_cache.set(key, {'saved_at': time(), 'data': data},
                                             custom_ttl=self._read_lifetime(path, data, self._read_ttl))
            return data
        preview = path == '/api/p/yt/import' and (
            (isinstance(body, dict) and body.get('dry')) or (isinstance(data, dict) and data.get('dry')))
        rejected = isinstance(data, dict) and data.get('ok') is False
        if not preview and not rejected and path in ('/api/p/yt/pl/new', '/api/p/yt/pl/rename', '/api/p/yt/pl/del',
                    '/api/p/yt/pl/move', '/api/p/yt/list', '/api/p/yt/sub',
                    '/api/p/yt/import', '/api/p/yt/subs/import'):
            self.clear_read_cache()
        return data

    def archive_audio(self, title, video_ids, *, server_ext='m4a', bitrate=None, target='server'):
        response = self.post('/api/p/yt/playlist-dl', {
            'title': title, 'ids': list(dict.fromkeys(video_ids)), 'target': target,
            'server_ext': server_ext, 'device_ext': server_ext,
            'bitrate': bitrate, 'device_bitrate': bitrate or 132000,
        })
        job = response.get('job') if isinstance(response, dict) else None
        if not isinstance(job, str) or not job:
            raise TubeHausError(200, 'ZMRD|HAUS did not return an audio download job')
        return job

    def start_video_download(self, payload):
        response = self.post('/api/p/yt/dl', payload)
        job = response.get('job') if isinstance(response, dict) else None
        if not isinstance(job, str) or not re.fullmatch(r'[a-f0-9]{16,32}', job):
            raise TubeHausError(200, 'ZMRD|HAUS did not return a download job')
        return job

    def download_status(self, kind, job):
        paths = {'video': '/api/p/yt/dl', 'playlist': '/api/p/yt/playlist-dl'}
        if kind not in paths or not re.fullmatch(r'[a-f0-9]{16,32}', str(job)):
            raise TubeHausError(400, 'Invalid download job')
        with self.request('GET', paths[kind], params={'job': job}) as response:
            return self._decode(response)

    def download_to_path(self, kind, job, destination):
        paths = {'video': '/api/p/yt/dl/file', 'playlist': '/api/p/yt/playlist-dl/file'}
        if kind not in paths or not re.fullmatch(r'[a-f0-9]{16,32}', str(job)):
            raise TubeHausError(400, 'Invalid download job')
        temporary_path = None
        try:
            with self.request('GET', paths[kind], params={'job': job}, stream=True) as response:
                with NamedTemporaryFile(dir=os.path.dirname(os.path.abspath(destination)),
                                        suffix='.part', delete=False) as output:
                    temporary_path = output.name
                    for chunk in response.iter_content(chunk_size=1024 * 128):
                        self._assert_current()
                        if chunk:
                            output.write(chunk)
            self._assert_current()
            os.replace(temporary_path, destination)
            temporary_path = None
            return True
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass

    def library(self, *, refresh=False):
        data = self.get('/api/p/yt/lib', refresh=refresh)
        if not isinstance(data, dict) or not isinstance(data.get('playlists'), dict):
            # TUBEHAUS :: Unified visible error branding.
            # raise TubeHausError(200, 'Invalid TUBEHAUS library')
            raise TubeHausError(200, 'Invalid ZMRD|HAUS library')
        return data

    def video(self, data, index=None):
        if isinstance(data, str):
            data = {'id': data}
        identifier = data.get('id') or data.get('videoId', '')
        thumbnails = data.get('videoThumbnails') or [{
            'url': self.base + f'/vi/{identifier}/mqdefault.jpg',
            'quality': 'medium', 'width': 320, 'height': 180,
        }]
        out = {'type': 'video', 'videoId': identifier, 'title': data.get('title') or identifier,
               'author': data.get('author', ''), 'authorId': data.get('authorId', ''),
               'lengthSeconds': data.get('len', data.get('lengthSeconds', 0)),
               'published': data.get('published', 0), 'viewCount': data.get('views', data.get('viewCount', 0)),
               'liveNow': bool(data.get('live') or data.get('liveNow')),
               'videoThumbnails': thumbnails,
               'indexId': identifier}
        if data.get('musicbrainzartistid'):
            out['musicbrainzartistid'] = data['musicbrainzartistid']
        if index is not None:
            out['index'] = index
        return out

    @staticmethod
    def metadata(data):
        out = {'id': data.get('id') or data.get('videoId', '')}
        for key in ('title', 'author', 'authorId', 'published'):
            out[key] = data.get(key, '')
        out['len'] = data.get('len', data.get('lengthSeconds', 0))
        out['views'] = data.get('views', data.get('viewCount', 0))
        if data.get('live') or data.get('liveNow'):
            out['live'] = True
        return out

    def playlists(self, *, refresh=False):
        library = self.library(refresh=refresh)
        if not self._valid_library_map(library['playlists'], 'playlists'):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS playlists')
        return [{'type': 'playlist', 'playlistId': pid, 'title': pl.get('title') or pid,
                 'videoCount': pl.get('count', 0), 'author': self.username,
                 'music': pl.get('music') is True, 'updated': pl.get('updated', 0),
                 'playlistThumbnail': self.base + '/vi/' + pl['first'] + '/mqdefault.jpg' if pl.get('first') else ''}
                for pid, pl in library['playlists'].items()]

    # TUBEHAUS :: Imported playlists can contain only IDs; resolve visible rows on demand.
    def _playlist_video_metadata(self, identifier):
        now = monotonic()
        with self._playlist_title_lock:
            generation, enabled = self._playlist_title_generation, self._playlist_title_enabled
            cached = self._playlist_title_cache.get(identifier) if enabled else None
            if cached and cached[0] > now:
                return cached[1]
        data = {}
        try:
            answer = self.get('/api/v1/videos/' + identifier, params={
                'fast': '1', 'fields': 'videoId,title,author,authorId,lengthSeconds,published,viewCount'})
            if (isinstance(answer, dict) and answer.get('videoId', identifier) == identifier
                    and isinstance(answer.get('title'), str) and answer['title'].strip()
                    and answer['title'] != identifier):
                data = answer
        except (requests.RequestException, ValueError, TypeError):
            pass  # Unavailable videos must not prevent the rest of the page from rendering.
        with self._playlist_title_lock:
            if enabled and generation == self._playlist_title_generation:
                self._playlist_title_cache[identifier] = (monotonic() + (1800 if data else 60), data)
                if len(self._playlist_title_cache) > 512:
                    oldest = min(self._playlist_title_cache, key=lambda k: self._playlist_title_cache[k][0])
                    self._playlist_title_cache.pop(oldest)
        return data

    def _resolve_playlist_titles(self, videos, *, uncached_limit=4):
        missing = list(dict.fromkeys(v['videoId'] for v in videos
            if re.fullmatch(r'[A-Za-z0-9_-]{11}', v['videoId'])
            and (not str(v.get('title') or '').strip() or v['title'] == v['videoId'])))
        if not missing:
            return videos
        # Reuse every cached title but bound uncached lookups on a cold page.
        now = monotonic()
        with self._playlist_title_lock:
            metadata = {vid: saved[1] for vid in missing
                        if self._playlist_title_enabled
                        and (saved := self._playlist_title_cache.get(vid)) and saved[0] > now}
        pending = [vid for vid in missing if vid not in metadata][:uncached_limit]
        if pending:
            with ThreadPoolExecutor(max_workers=min(2, len(pending))) as pool:
                metadata.update(zip(pending, pool.map(self._playlist_video_metadata, pending)))
        for video in videos:
            data = metadata.get(video['videoId'], {})
            if data and (not str(video.get('title') or '').strip() or video['title'] == video['videoId']):
                video['title'] = data['title']
                for key in ('author', 'authorId', 'lengthSeconds', 'published', 'viewCount'):
                    if not video.get(key) and data.get(key):
                        video[key] = data[key]
        return videos

    # def playlist(self, identifier, index=0, limit=100):
    def playlist(self, identifier, index=0, limit=100, resolve_titles=False, *, refresh=False):
        titles = {'likes': 'Likes', 'wl': 'Watch later', 'dislikes': 'Dislikes'}
        if identifier in titles:
            items = self.library(refresh=refresh).get(identifier, [])
            title = titles[identifier]
        else:
            data = self.get('/api/p/yt/pl', params={'id': identifier}, refresh=refresh)
            if not isinstance(data, dict) or data.get('error'):
                raise TubeHausError(200, 'Invalid ZMRD|HAUS playlist')
            items, title = data.get('items'), data.get('title') or identifier
        if not isinstance(items, list):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS playlist')
        start, size = max(0, int(index)), max(1, int(limit))
        page = items[start:start+size]
        if not self._valid_video_rows(page, allow_unavailable=True):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS playlist')
        # TUBEHAUS :: Keep raw bulk/cast calls fast; hydrate only explicit browse requests.
        # return {'type': 'playlist', 'playlistId': identifier, 'title': title, 'videoCount': len(items),
        #         'videos': [self.video(v, i) for i, v in enumerate(items[start:start+size], start)]}
        videos = [self.video(v, i) for i, v in enumerate(page, start)]
        if resolve_titles:
            videos = self._resolve_playlist_titles(videos)
        return {'type': 'playlist', 'playlistId': identifier, 'title': title,
                'videoCount': len(items), 'videos': videos}

    def create_playlist(self, title):
        return self.post('/api/p/yt/pl/new', {'title': title})

    def rename_playlist(self, identifier, title):
        return self.post('/api/p/yt/pl/rename', {'id': identifier, 'title': title})

    def delete_playlist(self, identifier):
        return self.post('/api/p/yt/pl/del', {'id': identifier})

    def move_playlist_video(self, identifier, source, target):
        return self.post('/api/p/yt/pl/move', {'id': identifier, 'from': int(source), 'to': int(target)})

    def set_list(self, identifier, video, on=True):
        return self.post('/api/p/yt/list', {'list': identifier, 'video': self.metadata(video), 'on': bool(on)})

    def capabilities(self, *, refresh=False):
        """One short-lived snapshot per native session, never written to disk."""
        self._assert_current()
        with self._cap_lock:
            if refresh or monotonic() >= self._cap_expiry:
                info = self.get('/api/p/health', refresh=True)
                self._assert_current()
                if not isinstance(info, dict) or info.get('ok') is not True:
                    raise TubeHausError(502, 'Invalid server health')
                self._capabilities = info
                self._cap_expiry = monotonic() + 120
            self._assert_current()
            return dict(self._capabilities)

    def subscriptions(self, *, refresh=False):
        library = self.library(refresh=refresh)
        rows = library.get('subs', {})
        groups = library.get('groups') or []
        grouped = {cid for group in (groups if isinstance(groups, list) else [])
                   if isinstance(group, dict) and isinstance(group.get('channels'), list)
                   for cid in group['channels'] if isinstance(cid, str)}
        if not self._valid_library_map(rows, 'subs'):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS subscriptions')
        return [{'authorId': cid, 'author': sub.get('name') or cid, 'grouped': cid in grouped,
                 'authorThumbnails': [{'url': sub.get('thumb', '')}]} for cid, sub in rows.items()]

    def subscribe(self, identifier, name='', on=True):
        return self.post('/api/p/yt/sub', {'id': identifier, 'name': name, 'on': bool(on)})

    def feed_page(self, offset, limit):
        data = self.get('/api/p/yt/feed')
        if not self._cacheable_read('/api/p/yt/feed', data):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS feed')
        rows = data['items']
        return [self.video(row) for row in rows[offset:offset + limit]], len(rows)

    def history(self, limit=40, offset=0, query=''):
        limit, offset = min(200, int(limit)), int(offset)
        data = self.get('/api/p/yt/hist', params={'n': limit, 'o': offset, 'q': query})
        if not isinstance(data, dict):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS history')
        items, total = data.get('items'), data.get('total')
        if (type(total) is not int or total < 0 or not self._valid_video_rows(items)
                or len(items) != min(max(0, limit), max(0, total - offset))):
            raise TubeHausError(200, 'Invalid ZMRD|HAUS history')
        return {'videos': [self.video(v) for v in items], 'total': total}

    def position(self, identifier, seconds=0, length=0, meta=None):
        body = {'id': identifier, 't': max(0, int(seconds)), 'len': max(0, int(length))}
        if meta:
            body['meta'] = self.metadata(meta)
        return self.post('/api/p/yt/pos', body)

    def positions(self, identifiers):
        return self.get('/api/p/yt/pos', params={'ids': ','.join(identifiers)})

    def remove_history(self, identifier):
        return self.post('/api/p/yt/hist/del', {'id': identifier})


    def music(self, what, params=None, *, refresh=False):
        if what == 'state':
            return self.get('/api/p/yt/mstate', refresh=refresh)
        if what not in ('search', 'mix', 'album', 'artist', 'lyrics', 'song'):
            # TUBEHAUS :: Unified visible error branding.
            # raise TubeHausError(400, 'Unsupported TUBEHAUS music operation')
            raise TubeHausError(400, 'Unsupported ZMRD|HAUS music operation')
        return self.get('/api/p/yt/music/' + what, params=params, refresh=refresh)
