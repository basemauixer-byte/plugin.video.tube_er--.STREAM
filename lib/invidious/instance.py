# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: instance.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import json
from dataclasses import replace
from requests import RequestException
import xbmcgui
import xbmcaddon
from .backend import read_backend, liked_playlist_id
from .tubehaus_api import TubeHausAPI, TubeHausError
from .resource_proxy import configure as configure_resources, stop as stop_resources, media_data, media_url
from threading import RLock, Thread


from invidious.database import (
    db
)

from invidious.regional import (
    locales,
    regions
)

from invidious.session import (
    IVSession
)

from invidious.extract import (
    IVPlaylists,
    IVPlaylist,
    IVResults,
    IVChannel,
    IVVideos,
    IVVideo
)

from invidious.ytdlp import (
    YtDlp
)

from invidious.streaming import resolve_playback
from invidious.diagnostics import record_event
from invidious import recommendations

from invidious.cache import (
    IVHistoryCache,
    IVCache
)

from invidious.utils import (
    show_notification,
    confirm
)

from urllib.parse import (
    urlunsplit,
    urlsplit
)

from functools import (
    wraps
)

from nuttig import (
    containerRefresh,
    localizedString,
    maybeLocalize,
    selectDialog,
    buildUrl,
    okDialog
)

from iapc import (
    public as iapc_public
)

from time import (
    perf_counter, time
)





def public(func=None, *, measure_wait=False):
    if func is None:
        return lambda target: public(target, measure_wait=measure_wait)

    @iapc_public
    @wraps(func)
    def guarded(self, *args, **kwargs):
        expected_profile = kwargs.pop('expected_profile', None)
        started = perf_counter() if measure_wait else None
        with self._backend_lock:
            if started is not None:
                kwargs['_lock_wait'] = perf_counter() - started
            self._ensure_backend()
            if expected_profile is not None and expected_profile != self.backend.request_token:
                return None
            return func(self, *args, **kwargs)
    return guarded


def _safe_get_str(setting_id, default=""):
    val = xbmcaddon.Addon("plugin.video.tube_er").getSetting(setting_id)
    return val if val else default

def _safe_get_bool(setting_id, default=False):
    val = xbmcaddon.Addon("plugin.video.tube_er").getSetting(setting_id)
    return val.lower() == 'true' if val else default

def _safe_get_float(setting_id, default=0.0):
    val = xbmcaddon.Addon("plugin.video.tube_er").getSetting(setting_id)
    try: return float(val) if val else default
    except: return default

def _safe_set_str(setting_id, value):
    xbmcaddon.Addon("plugin.video.tube_er").setSetting(setting_id, str(value))

def _remember(cache, key, value):
    """Keep the most recently used metadata without growing for a whole session."""
    cache.pop(key, None)
    cache[key] = value
    while len(cache) > 256:
        del cache[next(iter(cache))]
    return value


def cached(cache_key, expires_seconds=1800):
    def decorator(func):
        @wraps(func)
        def wrapper(self, item_id, *args, **kwargs):
            if not self.__cache_enabled__:
                return func(self, item_id, *args, **kwargs)
            cache = self.__cache__.setdefault(cache_key, {})
            if ((not (value := cache.get(item_id))) or ((expires := getattr(value, "__expires__", None)) and (time() >= expires))):
                value = func(self, item_id, *args, **kwargs)
                if value: value.__expires__ = int(time()) + expires_seconds
            return _remember(cache, item_id, value)
        return wrapper
    return decorator

class IVInstance(object):
    __headers__ = {"Accept-Language": "*"}

    def __init__(self, logger):
        self.logger = logger.getLogger(component="instance")
        from invidious.connect_pages import ChartPages, NextPage
        self._chart_pages = ChartPages()
        self._private_pages = ChartPages()
        self._connect_page = NextPage()
        self._backend_lock = RLock()
        self._recommendation_generation = 0
        self._recommendation_pending = False
        self._recommendation_stopped = False
        self.backend = None
        self.__session__ = IVSession(self.logger, headers=self.__headers__)
        self.__ytdlp__ = YtDlp(self.logger)
        self.__cache__ = {}
        self.__cache_enabled__ = True
        self.__persistent_cache__ = IVCache()
        self.__history_cache__ = IVHistoryCache()
        self._server_retry_at = 0

    def _ensure_backend(self):
        if read_backend() != self.backend:
            self.__setup__()

    @property
    def native(self):
        return self.__session__.native

    def __setup__(self):
        with self._backend_lock:
            self._setup_backend()

    def _setup_backend(self):
        self._recommendation_generation += 1
        self._chart_pages.clear()
        self._private_pages.clear()
        selected = read_backend()
        previous_backend = self.backend
        if previous_backend != selected or not hasattr(self, 'audio_session'):
            from .connect_session import AudioSession, RESUME
            self.audio_session = AudioSession()
            xbmcgui.Window(10000).clearProperty(RESUME)
        self.backend = selected
        if (uri := self.backend.url):
            self.__scheme__, self.__netloc__, *unused = urlsplit(uri)
            self.__url__ = buildUrl(uri, self.backend.api_path)
            self.__uri__ = urlunsplit((self.__scheme__, self.__netloc__, "", "", ""))
        else:
            self.__scheme__ = self.__netloc__ = self.__url__ = self.__uri__ = None

        self.__proxy__ = _safe_get_bool("instance.proxy")
        self.__locale__ = _safe_get_str("regional.locale")
        self.__region__ = _safe_get_str("regional.region")

        self.__session__.__setup__(selected)
        configure_resources(self.native, lambda: read_backend() == selected, logger=self.logger,
                            reuse=previous_backend == selected)
        self.__ytdlp__.__setup__()
        self.__cache_enabled__ = _safe_get_bool('cache.enabled', True)
        self.__cache__.clear()
        self.__persistent_cache__ = IVCache(backend=self.backend)
        if self.native is not None:
            self.native.configure_cache(self.__persistent_cache__,
                max(0, min(60, _safe_get_float('cache.ttl.server', 5))) * 60,
                is_current=lambda: read_backend() == selected,
                title_cache_enabled=self.__cache_enabled__)
        self.__history_cache__ = IVHistoryCache()
        self._server_retry_at = 0

    def __stop__(self):
        with self._backend_lock:
            self._recommendation_stopped = True
        stop_resources()
        self.__cache__.clear()
        self.__ytdlp__.__stop__()
        self.__session__.__stop__()
        self.logger.info("stopped")

    def __instances__(self): return self.__session__.__get__("https://api.invidious.io/instances.json", sort_by="location")

    def instances(self): return {instance["uri"]: f"({instance['region']})\t{name}" for name, instance in self.__instances__() if (instance["api"] and (instance["type"] in ("http", "https")))}

    @public
    def instance(self): return self.__url__

    @public
    def selectInstance(self):
        if self.native is not None:
            xbmcaddon.Addon("plugin.video.tube_er").openSettings()
            return False
        if (instances := self.instances()):
            uri = _safe_get_str("instance.uri")
            keys, values = list(instances.keys()), list(instances.values())
            preselect = keys.index(uri) if uri in keys else -1
            if (index := selectDialog(values, heading=41113, preselect=preselect)) > -1:
                _safe_set_str("instance.uri", keys[index])
                return True
        else: okDialog(maybeLocalize(90101))
        return False

    def __select__(self, ordered, setting, heading):
        keys, values = list(ordered.keys()), list(ordered.values())
        if ((index := selectDialog([f"({k}) {v}" for k, v in ordered.items()], preselect=(keys.index(current) if (current := _safe_get_str(setting)) in ordered else -1), heading=heading)) > -1):
            _safe_set_str(setting, keys[index])
            _safe_set_str(f"{setting}.text", values[index])

    @public
    def selectLocale(self): self.__select__(locales, "regional.locale", 41212)

    @public
    def selectRegion(self): self.__select__(regions, "regional.region", 41222)

    @public
    def clearCache(self):
        self._recommendation_generation += 1
        if self.backend.kind == 'tubehaus':
            db.clear_cache(self.backend.namespace + ':recommendation_trends:')
        self.__cache__.clear()
        xbmcgui.Window(10000).clearProperty('TubeEr_GlobalSearchCache')
        if self.native is not None:
            self.native.clear_read_cache(clear_all=self.__persistent_cache__.clear)
        else:
            self.__persistent_cache__.clear()
        self.__history_cache__.clear()
        show_notification("[ CACHED ITEMS CLEARED ... ]", time=3000)

    @public
    def fetchSid(self):
        selected, native, session = self.backend, self.native, self.__session__
        if native is not None:
            try:
                result = native.login()
                return result if read_backend() == selected else False
            except TubeHausError as error:
                if read_backend() == selected:
                    self.logger.error(error, notify=True)
                return False
        user, pwd = selected.username, selected.password
        if not (user and pwd):
            okDialog(maybeLocalize(30506), maybeLocalize(30507))
            return False

        try:
            with session.post(buildUrl(self.__uri__, "login"), data={"email": user, "password": pwd},
                              expected_backend=selected, notify=False) as response:
                if read_backend() != selected:
                    return False
                response.raise_for_status()
                sid_val = next((c.value for c in response.cookies
                                if c.name in ("SID", "_invidious_session") and c.value), None)
            if read_backend() != selected:
                return False
            if sid_val:
                _safe_set_str("auth.sid", sid_val)
                updated = replace(selected, sid=sid_val)
                if read_backend() != updated:
                    return False
                try:
                    xbmcaddon.Addon("plugin.video.tube_er").setSettingBool("auth.enabled", True)
                except Exception: pass
                if read_backend() != replace(updated, auth_enabled=True):
                    return False
                show_notification(maybeLocalize(30508))
                return True
        except Exception: pass
        if read_backend() == selected:
            okDialog(maybeLocalize(30508))
        return False

    def __regional__(self, regional, kwargs):
        kwargs["hl"] = self.__locale__
        if regional: kwargs["region"] = self.__region__
        elif "region" in kwargs: del kwargs["region"]

    __paths__ = {"video": "videos/{}", "channel": "channels/{}", "playlist": "playlists/{}", "videos": "channels/{}/videos", "playlists": "channels/{}/playlists", "streams": "channels/{}/streams", "shorts": "channels/{}/shorts", "channel_search": "channels/{}/search", "auth/playlists": "auth/playlists"}

    def __buildUrl__(self, key, *arg): return buildUrl(self.__url__, self.__paths__.get(key, key).format(*arg))

    def _native_read(self, key, *arg, refresh=False, **kwargs):
        if key == 'auth/playlists':
            return self.native.playlists(refresh=refresh)
        if key == 'auth/subscriptions':
            return self.native.subscriptions(refresh=refresh)
        if key == 'playlist':
            # Resolve titles for browsing only; retain cached titles on manual refresh.
            return self.native.playlist(arg[0], index=kwargs.get('index', 0), limit=kwargs.get('limit', 100),
                                        resolve_titles=kwargs.get('resolve_titles', False), refresh=refresh)

    def __get__(self, key, *arg, regional=True, **kwargs):
        self._ensure_backend()
        if self.native is not None and (key in ('auth/playlists', 'auth/subscriptions') or
                (key == 'playlist' and (arg[0].startswith('HP') or arg[0] in ('likes', 'wl', 'dislikes')))):
            selected = self.backend
            if read_backend() != selected:
                return None
            try:
                refresh = str(kwargs.pop('refresh', 'false')).lower() == 'true'
                if self.backend != selected or read_backend() != selected:
                    return None
                result = self._native_read(key, *arg, refresh=refresh, **kwargs)
                return result if self.backend == selected and read_backend() == selected else None
            except TubeHausError as error:
                if self.backend == selected and read_backend() == selected:
                    self.logger.error(error, notify=True)
                return None
        if self.__url__:
            self.__regional__(regional, kwargs)
            return self.__session__.__get__(self.__buildUrl__(key, *arg), **kwargs)

    def __map_get__(self, key, args, regional=True, **kwargs):
        self._ensure_backend()
        if self.__url__:
            self.__regional__(regional, kwargs)
            return self.__session__.__map_get__((self.__buildUrl__(key, arg) for arg in args), **kwargs)

    def _changed_library(self, *, native_invalidated=False):
        # Native POST invalidates before returning; direct callers still fence reads here.
        self.__cache__.clear()
        if self.native is None:
            self.__persistent_cache__.clear()
        elif not native_invalidated:
            # Public catalog pages keep their own TTL after account library edits.
            self.native.clear_read_cache()
        containerRefresh()

    def __post__(self, key, *arg, json=None, **kwargs):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return None
        self._ensure_backend()
        if self.backend != selected or read_backend() != selected:
            return None
        try:
            if key.startswith('auth/playlists/'):
                pid = key.split('/')[2]
                if (native is None and pid.startswith('HP')) or (native is not None and pid.startswith('IVPL')):
                    return None
            if native is not None and key.startswith('auth/playlists/') and key.endswith('/videos'):
                parts = key.split('/')
                pid = parts[2]
                if len(parts) != 4 or not (pid.startswith('HP') or pid in ('likes', 'dislikes', 'wl')):
                    return None
                vid = json['videoId']
                metadata = self.__get__('video', vid) or {'videoId': vid}
                if self.backend != selected or read_backend() != selected:
                    return None
                result = native.set_list(pid, metadata, True)
                result = {'success': bool(result.get('ok'))}
            elif native is not None and key.startswith('auth/playlists/'):
                return None
            else:
                result = self.__session__.__post__(self.__buildUrl__(key, *arg), json=json, **kwargs)
            if self.backend != selected or read_backend() != selected:
                return None
            if result and not (isinstance(result, dict) and result.get('success') is False):
                self._changed_library(native_invalidated=native is not None)
            return result
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return None

    def __delete__(self, key, *arg, **kwargs):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return None
        self._ensure_backend()
        if self.backend != selected or read_backend() != selected:
            return None
        try:
            if key.startswith('auth/playlists/'):
                pid = key.split('/')[2]
                if (native is None and pid.startswith('HP')) or (native is not None and pid.startswith('IVPL')):
                    return None
            if native is not None and key.startswith('auth/playlists/'):
                parts = key.split('/')
                if (len(parts) == 5 and parts[3] == 'videos' and parts[4]
                        and (pid.startswith('HP') or pid in ('likes', 'dislikes', 'wl'))):
                    # TubeHaus removes by video ID, never by an Invidious indexId.
                    result = native.set_list(parts[2], {'id': parts[4]}, False)
                elif len(parts) == 3 and pid.startswith('HP'):
                    result = native.delete_playlist(parts[2])
                else:
                    return None
                result = {'success': bool(result.get('ok'))}
            else:
                result = self.__session__.__delete__(self.__buildUrl__(key, *arg), **kwargs)
            if self.backend != selected or read_backend() != selected:
                return None
            if result and not (isinstance(result, dict) and result.get('success') is False):
                self._changed_library(native_invalidated=native is not None)
            return result
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return None

    @cached("videos", expires_seconds=1800)
    def __video__(self, videoId): return IVVideo(self.__get__("video", videoId))

    @cached("channels", expires_seconds=3600)
    def __channel__(self, channelId): return IVChannel(self.__get__("channel", channelId))

    def __get_playlist__(self, playlistId, **kwargs):
        self._ensure_backend()
        if playlistId.startswith('HP') and self.native is None:
            return None
        if playlistId.startswith('IVPL'):
            if self.native is not None:
                return None
            return self.__get__('auth/playlists/' + playlistId, regional=False, **kwargs)
        if self.backend.kind == 'tubehaus' and not (playlistId.startswith('HP') or playlistId in ('wl', 'likes', 'dislikes')):
            from invidious.playlist_pages import playlist_window, Cancelled
            selected = self.backend
            index, limit = kwargs.pop('index', 0), kwargs.pop('limit', 100)
            try:
                return playlist_window(
                    lambda page: self.__get__('playlist', playlistId, regional=False, **dict(kwargs, page=page)),
                    index, limit, cancelled=lambda: self.backend != selected or read_backend() != selected)
            except Cancelled:
                return None
            except ValueError as error:
                self.logger.warning(f'TUBEHAUS PLAYLIST INVALID ({type(error).__name__})')
                return None
        return self.__get__('playlist', playlistId, regional=False, **kwargs)

    @cached("playlists", expires_seconds=1800)
    def __playlist__(self, playlistId): return IVPlaylist(self.__get_playlist__(playlistId))

    def __fixUrl__(self, video):
        if video and (url := video.get("url")):
            split = urlsplit(url)
            query = split.query.split("&") if split.query else []
            if video["manifestType"] == "mpd" and self.__proxy__: query.append("local=true")
            video["url"] = urlunsplit((split.scheme or self.__scheme__, split.netloc or self.__netloc__, split.path, "&".join(query), split.fragment))
        return video

    # --- Original route (always used yt-dlp, even when API formats were ready):
    # @public
    # def video(self, **kwargs):
    #     if (videoId := kwargs.pop("videoId", None)):
    #         if (use_dash := kwargs.pop("use_dash", None)) is not None: kwargs["use_dash"] = use_dash
    #         return self.__ytdlp__.video(videoId, **kwargs)

    def _load_playback_video(self, videoId, timeout, cooldown=True):
        if not self.__url__ or (cooldown and time() < self._server_retry_at):
            return None
        try:
            params = {'hl': self.__locale__, 'region': self.__region__}
            # Server-issued YouTube URLs are tied to its egress IP. Request the
            # documented relay URLs rather than sending them directly to Kodi.
            if self.backend.kind == 'tubehaus' or self.__proxy__:
                params['local'] = 'true'
            response = self.__session__.get(
                self.__buildUrl__('video', videoId), notify=False, timeout=timeout,
                params=params)
            if response is None:
                self._server_retry_at = time() + 30
                return None
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                return None
            data = media_data(data)
            data['_server_base'] = self.backend.url
            data['_server_kind'] = self.backend.kind
            self._server_retry_at = 0
            return data
        except Exception as error:
            # TubeHausError stores the response code in .status, while
            # requests.HTTPError exposes it on .response.status_code.
            status = getattr(error, 'status', None) or getattr(getattr(error, 'response', None), 'status_code', None)
            if not isinstance(status, int) or not 100 <= status < 600 or status >= 500:
                self._server_retry_at = time() + 30
            self.logger.warning(f"PLAYBACK SERVER UNAVAILABLE ({type(error).__name__})")
            return None

    @public
    def connectURLs(self, ids, offset=0, local=False, alternate=False, songs=None, via_loopback=False):
        import re
        from .resource_proxy import connect_urls
        self._ensure_backend()
        if (self.native is None or read_backend() != self.backend or not isinstance(ids, list)
                or len(ids) > 200 or type(offset) is not int or not 0 <= offset <= 99000
                or not all(isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_-]{11}', v) for v in ids)):
            return []
        if isinstance(songs, list) and len(songs) == len(ids):
            from .connect_ui import tracks
            normalized = tracks(songs)
            if [s['id'] for s in normalized] == ids:
                self.audio_session.remember(normalized)
        return connect_urls(ids, offset, local=local is True, alternate=alternate is True, via_loopback=via_loopback is True)

    @public
    def connectPlan(self, mode, identifier='', query='', shelf='0', alternate=False, via_loopback=False):
        if self.native is None or self.backend != read_backend():
            return None
        return self.audio_session.plan(self, mode, identifier, query, shelf, alternate is True, via_loopback=via_loopback is True)

    @public
    def connectSave(self, op, row=None, destination='', name='', source=''):
        from invidious.connect_store import copy_playlist, save
        selected, native = self.backend, self.native

        def current():
            return native is not None and self.native is native and self.backend == selected == read_backend()

        if not current() or selected.kind != 'tubehaus':
            return False
        try:
            if op == 'copy':
                saved = copy_playlist(native, self.connectPlaylist, source, name, current)
            else:
                saved = save(native, op, row, destination, name)
            if saved and op in ('new', 'add', 'copy'):
                self.__cache__.clear()
            return bool(saved and current())
        except (TubeHausError, RequestException, ValueError, TypeError, KeyError) as error:
            self.logger.warning('Connect library: ' + type(error).__name__)
            return False

    @public
    def connectLibrary(self):
        selected = self.backend
        if self.native is None or read_backend() != selected:
            return []
        data = self.native.playlists()
        return data if read_backend() == selected else []

    @public
    def connectPlaylist(self, playlistId, index=0, limit=20, alternate=False, browse_page=False, playback=False):
        import re
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected or not re.fullmatch(r'[A-Za-z0-9_-]{2,100}', playlistId):
            return None
        index = max(0, int(index))
        from .connect_pages import PAGE_SIZES
        # Playback and copying fetch 100-track batches, without page prefetch/signing.
        playback = playback is True
        prefetch = not playback and int(limit) in PAGE_SIZES and (int(limit) < 100 or browse_page is True)
        limit = max(1, min(100, int(limit)))
        private = playlistId.startswith('HP') or playlistId in ('likes', 'wl', 'dislikes')
        generation = native._read_generation
        ttl = min(native._read_ttl, 300) if self.__cache_enabled__ else 0
        locale = self.__locale__
        endpoint = self.__buildUrl__('playlist', playlistId) if not private else None

        def current():
            return (self.native is native and native._read_generation == generation
                    and not self._recommendation_stopped and read_backend() == selected)

        def fetch(start):
            if not current():
                return None
            if private:
                page_key = (selected.request_token, generation, playlistId, start, limit)
                page = self._private_pages.read(page_key, min(30, ttl),
                        lambda: native.playlist(playlistId, start, limit))
                page = dict(page, videos=[dict(v) for v in page['videos']])
            else:
                # The foreground RPC holds _backend_lock. Never call another RPC
                # from the worker or switch to a different account mid-request.
                from invidious.playlist_pages import Cancelled, playlist_window

                def source(number):
                    def load():
                        with native.request('GET', endpoint, params={'page': number, 'hl': locale}) as response:
                            return response.json()

                    cache_key = (selected.request_token, generation, locale, playlistId, number)
                    return self._chart_pages.read(cache_key, ttl, load)

                try:
                    page = playlist_window(source, start, limit, cancelled=lambda: not current())
                except Cancelled:
                    return None
                # Title hydration mutates individual rows; keep cached source pages immutable.
                page['videos'] = [dict(v) if isinstance(v, dict) else v for v in page['videos']]
            if not current():
                return None
            return self._connect_titles(page, native, selected, bounded=prefetch, cached_only=playback)

        def key(start):
            return (id(native), selected.request_token, generation, playlistId, start, limit, playback)

        result = self._connect_page.take(key(index)) if ttl else None
        if result is None and current():
            if private:
                result = fetch(index)
            else:
                try:
                    result = fetch(index)
                except (TubeHausError, ValueError, RequestException):
                    if not current():
                        return None
                    page = self.rawPlaylist(playlistId, index=index, limit=limit)
                    result = self._connect_titles(page, native, selected, bounded=prefetch, cached_only=playback)
        if not current() or not result:
            return None
        total = result.get('videoCount')
        next_index = index + limit
        if (prefetch and ttl and isinstance(total, int) and next_index < total
                and len(result.get('videos') or []) == limit):
            self._connect_page.warm(key(next_index), lambda: fetch(next_index), ttl)
        if prefetch:
            # Sign only the visible page, after cache lookup. Never store URLs in a page cache.
            identifiers = [v.get('id') or v.get('videoId') for v in result.get('videos') or []
                           if isinstance(v, dict)]
            from .connect_ui import tracks
            self.audio_session.remember(tracks(result.get('videos')))
            urls = self.connectURLs(identifiers, index, False, alternate, expected_profile=selected.request_token)
            return dict(result, _connect_urls=urls) if current() else None
        return result

    @staticmethod
    def _connect_titles(result, native, selected, *, bounded=False, cached_only=False):
        import re
        if not isinstance(result, dict):
            return None
        videos = result.get('videos') or []
        if bounded or cached_only:
            # Starting playback must not wait for individual title lookups.
            native._resolve_playlist_titles([
                v for v in videos if isinstance(v, dict) and isinstance(v.get('videoId'), str)
            ], uncached_limit=0 if cached_only else 4)
            return result if read_backend() == selected else None
        from concurrent.futures import ThreadPoolExecutor
        missing = list(dict.fromkeys(v['videoId'] for v in videos if isinstance(v, dict)
            and re.fullmatch(r'[A-Za-z0-9_-]{11}', str(v.get('videoId', '')))
            and (not v.get('title') or v['title'] == v['videoId'])))
        if missing:
            with ThreadPoolExecutor(max_workers=2) as pool:
                data = dict(zip(missing, pool.map(native._playlist_video_metadata, missing)))
            for v in videos:
                if isinstance(v, dict) and v.get('videoId') in data and data[v['videoId']]:
                    v.update(data[v['videoId']])
        return result if read_backend() == selected else None

    @public
    def connectAudio(self, videoId):
        """Resolve one audio track through the configured TubeHaus session."""
        import re
        from .connect_audio import select_audio
        if not isinstance(videoId, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', videoId):
            return None
        self._ensure_backend()
        selected = self.backend
        if selected.kind != 'tubehaus' or self.native is None or read_backend() != selected:
            return None
        data = self._load_playback_video(videoId, 10, cooldown=False)
        if self.backend != selected or read_backend() != selected:
            return None
        return select_audio(data)

    @public(measure_wait=True)
    def video(self, *, _lock_wait=0, **kwargs):
        videoId = kwargs.pop('videoId', None)
        if not videoId:
            return None
        self.__ytdlp__._active_video_id = videoId
        selected_backend = self.backend
        def fetch_subtitle_server(requested_id):
            with self._backend_lock:
                if (read_backend() != selected_backend or self.backend != selected_backend
                        or not self.__ytdlp__._subtitle_request_current(requested_id)):
                    return None
                return self._load_playback_video(requested_id, timeout, cooldown=False)
        self.__ytdlp__._subtitle_server_fetcher = fetch_subtitle_server
        mode = kwargs.pop('playback_mode', None) or _safe_get_str('streaming.playback_mode', 'auto')
        timeout = max(1, min(10, _safe_get_float('streaming.server_timeout', 3)))
        if kwargs.get('quality') is None:
            kwargs['quality'] = (self.__ytdlp__._select_quality_interactive() if self.__ytdlp__._prompt_quality
                                 else self.__ytdlp__._default_quality)
        if mode == 'auto' and kwargs.get('quality') == 'custom':
            # API metadata cannot evaluate a yt-dlp expression; avoid a futile server round trip.
            mode = 'local'

        def attempt(route):
            started = perf_counter()
            stages = {'wait': _lock_wait}
            phase = 'preparation'
            try:
                if route == 'server':
                    phase = 'metadata'
                    try:
                        data = self._load_playback_video(videoId, timeout, cooldown=mode == 'auto')
                    finally:
                        stages['metadata'] = perf_counter() - started
                    phase = 'preparation'
                    preparing = perf_counter()
                    try:
                        result = self.__ytdlp__.server_video(data, videoId, **kwargs)
                    finally:
                        stages['prepare'] = perf_counter() - preparing
                    if result and result.get('url') and selected_backend.kind == 'tubehaus' and read_backend() == selected_backend:
                        # A prepared stream must not depend on optional history or recommendations.
                        try:
                            result['history_metadata'] = TubeHausAPI.metadata(data)
                        except Exception as error:
                            self.logger.warning(f'PLAYBACK HISTORY METADATA SKIPPED ({type(error).__name__})')
                        try:
                            self._remember_recommendations(selected_backend, videoId, data)
                        except Exception as error:
                            self.logger.warning(f'PLAYBACK RECOMMENDATIONS SKIPPED ({type(error).__name__})')
                else:
                    try:
                        result = self.__ytdlp__.video(videoId, use_service=route == 'service', **kwargs)
                    finally:
                        stages['prepare'] = perf_counter() - started
            except Exception as error:
                record_event('playback', route, 'error', perf_counter() - started,
                             type(error).__name__, stages=stages)
                self.logger.warning(f'PLAYBACK {route.upper()} FAILED ({type(error).__name__}, {phase})')
                raise
            elapsed = perf_counter() - started
            record_event('playback', route, 'ready' if result and result.get('url') else 'unavailable',
                         elapsed, stages=stages)
            self.logger.info(f"PLAYBACK {route.upper()} {'READY' if result else 'UNAVAILABLE'} [{elapsed:.2f}s]")
            return result

        return resolve_playback(mode, {route: lambda route=route: attempt(route)
                                      for route in ('server', 'local', 'service')})

    def channel(self, **kwargs):
        if (channelId := kwargs.pop("channelId", None)): return self.__channel__(channelId)

    @public
    def tabs(self, **kwargs):
        if (channelId := kwargs.pop("channelId", None)):
            channel = self.__channel__(channelId)
            return channel.get("tabs") if channel else None

    def __tab__(self, channelId, key, **kwargs):
        selected = self.backend
        if (continuation := kwargs.pop("continuation", None)): kwargs["continuation"] = continuation
        data = self.__get__(key, channelId, **kwargs)
        if self.backend != selected or read_backend() != selected:
            return None, None
        channel = self.__channel__(channelId)
        if self.backend != selected or read_backend() != selected:
            return None, None
        return (data, channel.get("channel") if channel else None)

    def _valid_list_rows(self, rows, identity):
        if not isinstance(rows, list):
            return False
        for row in rows:
            # Unavailable slots are intentionally skipped by the extractors.
            # Keep them in raw playlist pages so their source offsets survive.
            if not row:
                continue
            if not isinstance(row, dict):
                return False
            if (value := row.get(identity)) and (not isinstance(value, str) or row.get('error')):
                return False
        return True

    def _parse_channel_page(self, data, field):
        identity = 'playlistId' if field == 'playlists' else 'videoId'
        if not isinstance(data, dict) or data.get('error') or not self._valid_list_rows(data.get(field), identity):
            if data is not None:
                self.logger.warning('CHANNEL PAGE RESPONSE INVALID')
            return None
        try:
            return IVPlaylists(data[field]) if field == 'playlists' else IVVideos(data[field])
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
            self.logger.warning(f'CHANNEL PAGE RESPONSE INVALID ({type(error).__name__})')
            return None

    def _channel_page(self, channelId, key, **kwargs):
        selected, cache = self.backend, self.__persistent_cache__
        if read_backend() != selected:
            return None, None
        refresh = str(kwargs.pop('refresh', 'false')).lower() == 'true'
        if not kwargs.get('continuation'):
            kwargs.pop('continuation', None)
        prefix = 'channel_page_v3_' + json.dumps(
            [selected.api_path, channelId, self.__locale__, self.__region__], separators=(',', ':')) + ':'
        cache_key = prefix + json.dumps([key, kwargs], sort_keys=True, separators=(',', ':'))
        field = 'playlists' if key == 'playlists' else 'videos'
        if refresh:
            cache.clear(prefix=prefix)
            self.__cache__.get('channels', {}).pop(channelId, None)
        saved = cache.get(cache_key)
        if self.backend != selected or read_backend() != selected:
            return None, None
        if isinstance(saved, dict):
            prepared = self._parse_channel_page(saved.get('items'), field)
            if self.backend != selected or read_backend() != selected:
                return None, None
            if prepared is not None:
                return dict(saved['items'], **{field: prepared}), saved.get('channel')
        items, channel = self.__tab__(channelId, key, **kwargs)
        if self.backend != selected or read_backend() != selected:
            return None, None
        prepared = self._parse_channel_page(items, field)
        if self.backend != selected or read_backend() != selected:
            return None, None
        if prepared is None:
            return None, channel
        cache.set(cache_key, {'items': items, 'channel': channel},
            custom_ttl=int(_safe_get_float('cache.ttl.channels', 2.0)) * 3600)
        if self.backend != selected or read_backend() != selected:
            return None, None
        return dict(items, **{field: prepared}), channel

    @public
    def tab(self, key, **kwargs):
        if (channelId := kwargs.pop("channelId", None)):
            items, channel = self._channel_page(channelId, key, **kwargs)
            if not isinstance(items, dict):
                return (None, None, channel)
            return (items['videos'], ({"continuation": cont} if (cont := items.get("continuation")) else None), channel)

    @public
    def playlists(self, **kwargs):
        if (channelId := kwargs.pop("channelId", None)):
            items, channel = self._channel_page(channelId, 'playlists', **kwargs)
            if not isinstance(items, dict):
                return (None, None, channel)
            return (items['playlists'], ({"continuation": cont} if (cont := items.get("continuation")) else None), channel)

    def _account_listing(self, key, category, ttl=None, **kwargs):
        selected, native, cache = self.backend, self.native, self.__persistent_cache__
        current = lambda: self.backend == selected and read_backend() == selected
        if not current():
            return (None, None, None)
        refresh = str(kwargs.pop('refresh', 'false')).lower() == 'true'
        playlists = key == 'auth/playlists'
        cache_key = None if native is not None else 'account_list_v1_' + json.dumps(
            [selected.api_path, key], separators=(',', ':'))

        def parse(raw):
            if raw is None:
                return None
            try:
                if playlists:
                    if not self._valid_list_rows(raw, 'playlistId'):
                        raise ValueError('Invalid playlists')
                    return IVPlaylists(raw)
                if not isinstance(raw, list) or any(
                        not isinstance(row, dict) or row.get('error')
                        or not isinstance(row.get('authorId'), str) or not row['authorId'] for row in raw):
                    raise ValueError('Invalid subscriptions')
                return raw
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
                self.logger.warning(f'ACCOUNT LIST INVALID ({type(error).__name__})')
                return None

        if native is None and not refresh:
            raw = cache.get(cache_key)
            if not current():
                return (None, None, None)
            items = parse(raw)
            if items is not None:
                return (items, None, localizedString(category)) if current() else (None, None, None)
        raw = (self.__get__(key, refresh=refresh, **kwargs) if native is not None
               else self.__get__(key, **kwargs))
        if not current():
            return (None, None, None)
        items = parse(raw)
        if items is None or not current():
            return (None, None, None)
        if native is None:
            cache.set(cache_key, raw, custom_ttl=ttl if ttl is not None
                      else int(_safe_get_float('cache.ttl.channels', 2.0)) * 3600)
        return (items, None, localizedString(category)) if current() else (None, None, None)

    @public
    def user_playlists(self, **kwargs):
        return self._account_listing('auth/playlists', 32002, ttl=3600, **kwargs)

    @public
    def subscriptions(self, **kwargs):
        return self._account_listing('auth/subscriptions', 30120, **kwargs)

    @public
    def watch_history(self, **kwargs):
        try:
            page = max(1, int(kwargs.get("page", 1)))
        except (TypeError, ValueError, OverflowError):
            self.logger.warning('HISTORY PAGE INVALID')
            return (None, None, None)
        if self.native is not None:
            selected, native = self.backend, self.native
            if read_backend() != selected:
                return (None, None, None)
            try:
                limit = max(1, min(200, int(_safe_get_float('playlist.limit', 25))))
                data = native.history(limit, (page - 1) * limit)
                if self.backend != selected or read_backend() != selected:
                    return (None, None, None)
                videos = IVVideos(data['videos'])
                if self.backend != selected or read_backend() != selected:
                    return (None, None, None)
                return (videos, {'page': page + 1} if page * limit < data['total'] else None, localizedString(32010))
            except TubeHausError as error:
                if self.backend == selected and read_backend() == selected:
                    self.logger.error(error, notify=True)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
                if self.backend == selected and read_backend() == selected:
                    self.logger.warning(f'HISTORY RESPONSE INVALID ({type(error).__name__})')
            return (None, None, None)
        limit = int(_safe_get_float("playlist.limit", 25))
        is_refresh = str(kwargs.pop("refresh", "false")).lower() == "true"
        cache_key_hist = f"history_api_ids_{page}"

        api_video_ids = None if is_refresh else self.__persistent_cache__.get(cache_key_hist)
        if not api_video_ids:
            api_video_ids = self.__get__("auth/history", page=page)
            if api_video_ids: self.__persistent_cache__.set(cache_key_hist, api_video_ids, custom_ttl=1800)

        if api_video_ids:
            if missing_ids := db.get_missing_history_ids(api_ids=api_video_ids):
                db.sync_history(self.__map_get__("video", missing_ids), page=page)

        db_items = db.get_history(limit=limit, offset=(page - 1) * limit)
        items = [IVVideo(v) for v in db_items if v]
        return (items, {"page": page + 1} if len(items) == limit else None, localizedString(32010))

    @public
    def likeVideo(self, videoId):
        selected_backend = self.backend
        playlist_id = liked_playlist_id()
        if not playlist_id:
            show_notification(localizedString(90012), is_error=True, time=5000)
            return False
        try:
            result = self.__post__(f"auth/playlists/{playlist_id}/videos", json={"videoId": videoId})
            if self.backend != selected_backend or read_backend() != selected_backend:
                return False
            if result and result.get("success"):
                show_notification(localizedString(90010), time=2000)
                return True
        except: pass
        if self.backend != selected_backend or read_backend() != selected_backend:
            return False
        show_notification(localizedString(90011), is_error=True, time=5000)
        return False

    @public
    def removeLikedVideo(self, target_index):
        if (playlist_id := liked_playlist_id()): return self.removeVideoFromPlaylist(playlist_id, target_index)
        return False

    @public
    def removeVideoFromPlaylist(self, playlistId, target_index):
        selected_backend = self.backend
        if self.native is not None and not (playlistId.startswith('HP') or playlistId in ('likes', 'dislikes', 'wl')):
            return False
        try:
            res = self.__delete__(f"auth/playlists/{playlistId}/videos/{target_index}")
            if self.backend != selected_backend or read_backend() != selected_backend:
                return False
            if res and res.get("success"):
                show_notification(f"[COLOR limegreen]INFO[/COLOR]  [ VIDEO ODEBRÁNO Z PLAYLISTU ... ]", time=2000)
                return True
        except: pass
        if self.backend != selected_backend or read_backend() != selected_backend:
            return False
        show_notification("Video se nepodařilo odebrat", is_error=True)
        return False

    @public
    def deletePlaylist(self, playlistId):
        selected_backend = self.backend
        if self.native is not None and not playlistId.startswith('HP'):
            return False
        if not confirm() or self.backend != selected_backend or read_backend() != selected_backend:
            return False
        try:
            res = self.__delete__(f"auth/playlists/{playlistId}")
            if self.backend != selected_backend or read_backend() != selected_backend:
                return False
            if res and res.get("success"):
                show_notification("[COLOR limegreen]INFO[/COLOR]  [ PLAYLIST BYL SMAZÁN ... ]", time=2000)
                return True
        except: pass
        return False

    @public
    def renamePlaylist(self, playlistId, current_title):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if (native is None and playlistId.startswith('HP')) or (native is not None and not playlistId.startswith('HP')):
            return False
        if not (new_title := xbmcgui.Dialog().input(localizedString(32012), defaultt=current_title)) or new_title == current_title: return False
        if self.backend != selected or read_backend() != selected:
            return False
        try:
            if native is not None:
                res = native.rename_playlist(playlistId, new_title)
                if self.backend != selected or read_backend() != selected:
                    return False
                if res.get('ok'):
                    self._changed_library(native_invalidated=True)
                    return True
                return False
            res = self.__session__.patch(self.__buildUrl__(f"auth/playlists/{playlistId}"), json={"title": new_title})
            if self.backend != selected or read_backend() != selected:
                return False
            if res.status_code in (200, 204) or (res.text and "success" in res.text):
                show_notification(f"[COLOR limegreen]INFO[/COLOR]  [ PŘEJMENOVÁNO NA : {new_title} ]", time=2500)
                self._changed_library()
                return True
        except Exception as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(type(error).__name__, notify=True)
        return False

    @public
    def addVideoToPlaylistDialog(self, videoId):
        selected_backend = self.backend
        items = self.__get__("auth/playlists")
        if self.backend != selected_backend or read_backend() != selected_backend:
            return False
        if not items:
            show_notification("[COLOR limegreen]INFO[/COLOR]  [ NENALEZENY ŽÁDNÉ PLAYLISTY ... ]", is_error=True)
            return False
        names, ids = [p.get("title", "Unknown") for p in items], [p.get("playlistId", "") for p in items]
        if (selected := xbmcgui.Dialog().select(localizedString(32013), names)) > -1:
            if self.backend != selected_backend or read_backend() != selected_backend:
                return False
            try:
                res = self.__post__(f"auth/playlists/{ids[selected]}/videos", json={"videoId": videoId})
                if self.backend != selected_backend or read_backend() != selected_backend:
                    return False
                if res and res.get("success"):
                    show_notification(f"[COLOR limegreen]INFO[/COLOR]  [ PŘIDÁNO DO : {names[selected]} ]", time=2000)
                    return True
            except: pass
            if self.backend != selected_backend or read_backend() != selected_backend:
                return False
            show_notification("Chyba při přidávání", is_error=True)
        return False

    @public
    def playlist(self, **kwargs):
        selected = self.backend
        limit = int(_safe_get_float("playlist.limit", 25.0))
        if (playlistId := kwargs.pop("playlistId", None)):
            page_index, is_refresh = int(kwargs.pop("index", 0)), str(kwargs.pop("refresh", "false")).lower() == "true"
            kwargs.pop("limit", None)
            if playlistId.startswith(('HP', 'IVPL')) or (self.native is not None and playlistId in ('likes', 'wl', 'dislikes')):
                # TUBEHAUS :: Resolve missing native playlist titles only on this visible page.
                # item = self.__get_playlist__(playlistId, index=page_index, limit=limit)
                params = {'index': page_index, 'limit': limit}
                if self.native is not None:
                    params['resolve_titles'] = True
                    params['refresh'] = is_refresh
                item = self.__get_playlist__(playlistId, **params)
                if item is None or self.backend != selected or read_backend() != selected:
                    return (None, None, None)
                end = page_index + len(item['videos'])
                return (IVVideos(item['videos']), {'index': end} if end < item['videoCount'] else None, item['title'])
            item = self._public_playlist_page(playlistId, page_index, limit, refresh=is_refresh, **kwargs)
            if self.backend != selected or read_backend() != selected:
                return (None, None, None)

            if not item or not isinstance(item, dict) or "videos" not in item or not item["videos"]:
                return (IVVideos([]), None, localizedString(32014))

            items, count = item["videos"], len(item["videos"])
            end, total = page_index + count, item.get('videoCount')
            more = end < total if type(total) is int and total >= end else count >= limit
            return (IVVideos(items), ({"index": end} if more else None), item.get("title", "Playlist"))

    def _valid_public_playlist_page(self, item, index):
        if not isinstance(item, dict) or item.get('error') or not self._valid_list_rows(item.get('videos'), 'videoId'):
            return False
        total = item.get('videoCount')
        return bool(item['videos']) or (type(total) is int and 0 <= total <= index)

    def _public_playlist_page(self, playlistId, index, limit, *, refresh=False, **kwargs):
        selected, cache = self.backend, self.__persistent_cache__
        if read_backend() != selected:
            return None
        schema = 'playlist_data_v4_' if selected.kind == 'tubehaus' else 'playlist_data_v3_'
        prefix = schema + json.dumps(
            [selected.api_path, playlistId, self.__locale__], separators=(',', ':')) + ':'
        cache_key = prefix + f'{index}_{limit}'
        if refresh:
            cache.clear(prefix=prefix)
        item = cache.get(cache_key)
        if self.backend != selected or read_backend() != selected:
            return None
        if self._valid_public_playlist_page(item, index):
            return item
        item = self.__get_playlist__(playlistId, index=index, limit=limit, **kwargs)
        if self.backend != selected or read_backend() != selected:
            return None
        valid = self._valid_public_playlist_page(item, index)
        if not valid:
            show_notification("[COLOR limegreen]RESCUE[/COLOR]  [ YT-DLP PLAYLIST FALLBACK ]", time=3000)
            fallback = self.__ytdlp__.playlist_fallback(playlistId, index, limit)
            if self.backend != selected or read_backend() != selected:
                return None
            valid = self._valid_public_playlist_page(fallback, index)
            if valid:
                item = fallback
        if valid:
            cache.set(cache_key, item,
                custom_ttl=int(_safe_get_float("cache.ttl.playlists", 4.0)) * 3600)
            return item if self.backend == selected and read_backend() == selected else None
        return None

    def __feeds__(self, keys):
        cache = self.__cache__.setdefault("channels", {}) if self.__cache_enabled__ else None
        for channel in self.__map_get__("channel", keys):
            if channel:
                videos = channel.pop("latestVideos", [])[:15]
                if cache is not None:
                    _remember(cache, channel["authorId"], IVChannel(channel))
                yield from (IVVideo(video) for video in videos if video)

    def __channels__(self, keys): return (self.__channel__(key) for key in keys)

    def _parse_video_page(self, data):
        if data is None:
            return None
        if not isinstance(data, list) or any(
                not isinstance(row, dict) or 'error' in row
                or not isinstance(row.get('videoId'), str) or not row['videoId']
                for row in data):
            self.logger.warning('VIDEO LIST RESPONSE INVALID')
            return None
        try:
            return IVVideos(media_data(data))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
            self.logger.warning(f'VIDEO LIST RESPONSE INVALID ({type(error).__name__})')
            return None

    def __videos__(self, *args, **kwargs):
        selected, cache = self.backend, self.__persistent_cache__
        if read_backend() != selected:
            return None
        refresh = str(kwargs.pop('refresh', 'false')).lower() == 'true'
        cache_key = 'videos_v3_' + json.dumps(
            [selected.api_path, args, kwargs, self.__locale__, self.__region__], sort_keys=True)
        if not refresh:
            try:
                cached = self._parse_video_page(cache.get(cache_key))
                if cached is not None:
                    return cached if self.backend == selected and read_backend() == selected else None
            except Exception as error:
                self.logger.warning(f'VIDEO LIST CACHE READ FAILED ({type(error).__name__})')
        if self.backend != selected or read_backend() != selected:
            return None
        data = self.__get__(*args, **kwargs)
        if self.backend != selected or read_backend() != selected:
            return None
        videos = self._parse_video_page(data)
        if videos is not None and self.backend == selected and read_backend() == selected:
            try:
                cache.set(cache_key, data)
            except Exception as error:
                self.logger.warning(f'VIDEO LIST CACHE WRITE FAILED ({type(error).__name__})')
        return videos if self.backend == selected and read_backend() == selected else None

    @public
    def popular(self, **kwargs): return self.__videos__("popular", regional=False, **kwargs)

    @public
    def trending(self, **kwargs):
        return self.__videos__("trending", **kwargs)

    @staticmethod
    def _valid_search_page(results):
        if not isinstance(results, list):
            return False
        identities = {'video': 'videoId', 'channel': 'authorId', 'playlist': 'playlistId'}
        for item in results:
            if not isinstance(item, dict) or 'error' in item:
                return False
            kind = item.get('type')
            if not isinstance(kind, str) or not kind:
                return False
            identity = identities.get(kind)
            if identity and (not isinstance(item.get(identity), str) or not item[identity]):
                return False
        return True

    def _parse_search_page(self, results, *, raw=False):
        if results is None:
            return None
        if not self._valid_search_page(results):
            self.logger.warning('SEARCH RESPONSE INVALID')
            return None
        if raw:
            return results
        try:
            order = {'channel': 0, 'playlist': 1, 'video': 2}
            return IVResults(sorted(results, key=lambda row: order.get(row['type'], 3)))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
            self.logger.warning(f'SEARCH RESPONSE INVALID ({type(error).__name__})')
            return None

    @public
    def search(self, query, channelId=None, notify=True, raw=False):
        selected = self.backend
        if channelId is not None and (not isinstance(channelId, str) or channelId in ('.', '..') or not 1 <= len(channelId) <= 128
                or not all(c.isalnum() or c in '_@.-' for c in channelId)):
            return None
        params = dict(query)
        if channelId is not None:
            try:
                params['page'] = int(params.get('page', 1))
            except (ValueError, TypeError, OverflowError):
                return None
            if not 1 <= params['page'] <= 20:
                return None
            params.pop('limit', None)
        refresh = str(params.pop('refresh', 'false')).lower() == 'true'
        ttl, prefix, cache_key = 0, None, None
        try:
            if _safe_get_bool('cache.enabled', True):
                ttl = max(0, min(60, int(_safe_get_float('cache.ttl.search', 5)))) * 60
            if ttl or refresh:
                scope = dict(params)
                page, limit = scope.pop('page', 1), scope.pop('limit', 20)
                if channelId is not None:
                    scope['channelId'] = channelId
                # Capture the namespace before I/O, including when a settings
                # callback replaces the configured service cache.
                kind = 'channel_search_v1_' if channelId is not None else 'search_page_v1_'
                prefix = selected.namespace + ':' + kind + json.dumps(
                    [selected.api_path, self.__locale__, self.__region__, scope], sort_keys=True) + ':'
                cache_key = prefix + json.dumps([page, limit])
        except Exception as error:
            self.logger.warning(f'SEARCH CACHE CONFIG FAILED ({type(error).__name__})')
        if refresh and prefix:
            try:
                db.clear_cache(prefix=prefix)
            except Exception as error:
                self.logger.warning(f'SEARCH CACHE CLEAR FAILED ({type(error).__name__})')
        if ttl and cache_key and not refresh:
            try:
                saved = db.get_cache(cache_key)
                if (isinstance(saved, dict) and type(saved.get('saved_at')) in (int, float)
                        and 0 <= time() - saved['saved_at'] < ttl):
                    cached = self._parse_search_page(saved.get('data'), raw=raw)
                    if cached is not None:
                        return cached if read_backend() == selected else None
            except Exception as error:
                self.logger.warning(f'SEARCH CACHE READ FAILED ({type(error).__name__})')
        data = (self.__get__('channel_search', channelId, notify=False, **params)
                if channelId is not None else self.__get__('search', notify=notify, **params))
        if read_backend() != selected:
            return None
        results = self._parse_search_page(data, raw=raw)
        if results is not None and ttl and cache_key:
            try:
                db.set_cache(cache_key, {'saved_at': time(), 'data': data}, ttl)
            except Exception as error:
                self.logger.warning(f'SEARCH CACHE WRITE FAILED ({type(error).__name__})')
        return results if read_backend() == selected else None

    @public
    def channelSearch(self, channelId, q, page=1, refresh=False):
        selected = self.backend
        if not isinstance(channelId, str) or not channelId or not isinstance(q, str) or not q.strip():
            return None, None
        try:
            page = int(page)
        except (ValueError, TypeError, OverflowError):
            return None, None
        # TubeHaus clamps larger page numbers to page 20; never repeat it.
        if not 1 <= page <= 20:
            return None, None
        items = self.search({'q': q.strip(), 'page': page, 'refresh': refresh}, channelId=channelId)
        if items is None or self.backend != selected or read_backend() != selected:
            return None, None
        next_page = {'page': page + 1} if getattr(items, 'source_count', len(items)) and page < 20 else None
        return items, next_page


    @public
    def backendInfo(self):
        return {'type': self.backend.kind, 'label': self.backend.label, 'url': self.backend.url,
                'namespace': self.backend.namespace}

    @public
    def rawSearch(self, query, page=1, limit=None, rewrite=True):
        params = {'q': query, 'page': page, 'type': 'video'}
        if limit:
            params['limit'] = limit
        data = self.__get__('search', **params)
        return media_data(data) if rewrite else data

    @public
    def rawVideo(self, videoId):
        return self.__get__('video', videoId)

    def _remember_recommendations(self, backend, video_id, data):
        key = backend.namespace + ':recommendation_seeds'
        saved = db.get_cache(key)
        saved = saved if isinstance(saved, dict) else {}
        batches = saved.get('batches')
        batches = batches if isinstance(batches, dict) else {}
        previous = saved.get('seen')
        previous = previous if isinstance(previous, list) else []
        related = recommendations.candidates(data.get('recommendedVideos'), limit=15)
        if related:
            batches.pop(video_id, None)
            batches = dict([(video_id, related), *batches.items()][:8])
        seen = [video_id, *[vid for vid in previous if isinstance(vid, str) and vid != video_id]][:100]
        if related or seen != saved.get('seen'):
            db.set_cache(key, {'batches': batches, 'seen': seen}, recommendations.SNAPSHOT_TTL)

    def _recommendation_trends(self, selected):
        try:
            response = self.__session__.get(self.__buildUrl__('trending'), notify=False, timeout=3,
                                             expected_backend=selected,
                                             params={'hl': self.__locale__, 'region': self.__region__})
            if response is not None:
                with response:
                    if response.ok:
                        return response.json()
        except (RequestException, ValueError):
            pass
        return None

    def _refresh_recommendations(self, selected, key, saved):
        if self._recommendation_pending or self._recommendation_stopped or self.native is None:
            return
        self._recommendation_pending = True
        generation = self._recommendation_generation
        request = self.native.request
        url = self.__buildUrl__('trending')
        params = {'hl': self.__locale__, 'region': self.__region__}

        def fetch():
            with request('GET', url, params=params, timeout=3) as response:
                return response.json() if response.ok else None

        def worker():
            try:
                started = time()
                try:
                    rows = recommendations.candidates(fetch())
                except (RequestException, ValueError):
                    rows = []
                with self._backend_lock:
                    if (not self._recommendation_stopped and self._recommendation_generation == generation
                            and self.backend == selected and read_backend() == selected):
                        db.set_cache(key, {'attempted': started, 'rows': rows or saved['rows']},
                                     recommendations.SNAPSHOT_TTL)
            finally:
                with self._backend_lock:
                    self._recommendation_pending = False

        try:
            Thread(target=worker, name='TUBEER-recommendations', daemon=True).start()
        except RuntimeError:
            self._recommendation_pending = False

    @staticmethod
    def _resume_position(pos):
        if (isinstance(pos, (list, tuple)) and len(pos) == 2
                and all(type(value) is int for value in pos)):
            start, total = pos
            if 0 < start < total and start * 10 < total * 9:
                return start, total
        return None

    @public
    def resumeVideos(self, limit=12):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return []
        try:
            limit = max(1, min(36, int(limit)))
            rows = native.history(36)['videos']
            eligible = {row['videoId']: row for row in rows if not row.get('liveNow')}
            if not eligible or read_backend() != selected:
                return []
            positions = native.positions(eligible)
            if not isinstance(positions, dict) or read_backend() != selected:
                return []
            result = []
            for video_id, row in eligible.items():
                if pos := self._resume_position(positions.get(video_id)):
                    start, total = pos
                    result.append(dict(row, resume_start=start, resume_total=total))
                    if len(result) == limit:
                        break
            return result
        except TubeHausError as error:
            if read_backend() == selected:
                self.logger.warning(error)
            return []

    @public
    def homeRecommendations(self, limit=20):
        selected = self.backend
        if selected.kind != 'tubehaus' or read_backend() != selected:
            return []
        try:
            limit = min(40, max(1, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        interval = min(240, max(5, _safe_get_float('home.recommendations.interval', 30))) * 60
        key = selected.namespace + ':recommendation_trends:' + json.dumps(
            [self.__locale__, self.__region__], separators=(',', ':'))
        saved = db.get_cache(key) or {}
        now = time()
        if saved.get('rows'):
            if now - saved.get('attempted', 0) >= interval:
                self._refresh_recommendations(selected, key, saved)
            trends = saved
        else:
            trends = recommendations.snapshot(saved, now=now, interval=interval,
                     fetch=lambda: self._recommendation_trends(selected))
        if read_backend() != selected:
            return []
        if trends is not saved:
            db.set_cache(key, trends, recommendations.SNAPSHOT_TTL)
        learned = db.get_cache(selected.namespace + ':recommendation_seeds') or {}
        return recommendations.rank(learned.get('batches', {}).values(), trends.get('rows', []),
                                    learned.get('seen', []), limit)

    @public
    def rawPlaylist(self, playlistId, index=0, limit=100, fallback=False):
        selected = self.backend
        if fallback and not playlistId.startswith(('HP', 'IVPL')) and playlistId not in ('likes', 'wl', 'dislikes'):
            result = self._public_playlist_page(playlistId, index, limit)
        else:
            result = self.__get_playlist__(playlistId, index=index, limit=limit)
        return result if self.backend == selected and read_backend() == selected else None

    @public
    def musicStarter(self, limit=12, refresh=False):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        limit = min(30, max(1, int(limit)))
        key = selected.namespace + ':music_starter:' + recommendations.MUSIC_STARTER_PLAYLIST
        rows = None if refresh else db.get_cache(key)
        if not isinstance(rows, list):
            try:
                data = native.get('/api/v1/playlists/' + recommendations.MUSIC_STARTER_PLAYLIST)
            except TubeHausError:
                data = None
            rows = recommendations.candidates(data.get('videos') if isinstance(data, dict) else None)
            if read_backend() != selected:
                return None
            db.set_cache(key, rows, 3600 if rows else 300)
        for row in rows[:limit]:
            row['videoThumbnails'] = [{'quality': 'medium',
                'url': selected.url + '/vi/' + row['videoId'] + '/mqdefault.jpg'}]
        return {'videos': rows[:limit]}

    @public
    def createPlaylist(self, title=None):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        title = title or xbmcgui.Dialog().input(localizedString(49934))
        if not title or not title.strip():
            return False
        if self.backend != selected or read_backend() != selected:
            return False
        try:
            if native is not None:
                result = native.create_playlist(title.strip())
                ok = result.get('ok')
            else:
                result = self.__post__('auth/playlists', json={'title': title.strip(), 'privacy': 'private'})
                ok = result is not None and not (isinstance(result, dict) and result.get('success') is False)
            if self.backend != selected or read_backend() != selected:
                return False
            if ok:
                # Native POST already cleared its metadata cache; the legacy
                # adapter completed truthy results, including the UI refresh.
                if native is not None or not result:
                    self._changed_library(native_invalidated=native is not None)
                return True
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
        return False

    @public
    def setVideoList(self, videoId, listId='wl', on=True):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if native is None or listId not in ('likes', 'dislikes', 'wl'):
            return False
        try:
            meta = self.__get__('video', videoId) if on else None
            if self.backend != selected or read_backend() != selected:
                return False
            result = native.set_list(listId, meta or {'id': videoId}, on)
            if self.backend != selected or read_backend() != selected:
                return False
            ok = bool(result.get('ok'))
            if ok:
                self._changed_library(native_invalidated=True)
            return ok
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False

    @public
    def movePlaylistVideo(self, playlistId, source, target, video_id=None):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if (native is None or not playlistId.startswith('HP') or not isinstance(video_id, str)
                or not recommendations.VIDEO_ID.fullmatch(video_id) or min(source, target) < 0):
            return False
        try:
            page = native.playlist(playlistId, index=source, limit=1, refresh=True)
            if (target >= page['videoCount'] or not page['videos']
                    or page['videos'][0]['videoId'] != video_id
                    or self.backend != selected or read_backend() != selected):
                return False
            ok = native.move_playlist_video(playlistId, source, target).get('ok')
            if self.backend != selected or read_backend() != selected:
                return False
            if ok:
                self._changed_library(native_invalidated=True)
            return bool(ok)
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False

    @public
    def recordWatch(self, videoId, seconds=0, length=0, meta=None, profile=None, *, resolved_meta=None):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if profile is not None and profile != self.backend.namespace:
            return False
        try:
            if native is not None:
                metadata_cache = self.__cache__.setdefault('history_metadata', {}) if self.__cache_enabled__ else {}
                if isinstance(resolved_meta, dict) and resolved_meta.get('id') == videoId:
                    complete = dict(resolved_meta)
                else:
                    if videoId not in metadata_cache:
                        metadata = self.__get__('video', videoId) or {'id': videoId}
                    else:
                        metadata = metadata_cache[videoId]
                    if self.backend != selected or read_backend() != selected:
                        return False
                    complete = dict(_remember(metadata_cache, videoId, metadata))
                if meta:
                    complete.update({key: value for key, value in meta.items() if value not in (None, '')})
                if length:
                    complete['len'] = int(length)
                if self.backend != selected or read_backend() != selected:
                    return False
                result = bool(native.position(videoId, seconds, length, complete).get('ok'))
                return result if self.backend == selected and read_backend() == selected else False
            if self.backend.auth_enabled and self.backend.sid:
                return bool(self.__post__('auth/history', json={'videoId': videoId}))
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.warning(error)
        return False

    @public
    def serverFeed(self, limit=29, page=1):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return (None, None)
        try:
            limit, page = max(1, int(limit)), max(1, int(page))
            end = limit * page
            rows, total = native.feed_page(end - limit, limit)
            if self.backend != selected or read_backend() != selected:
                return (None, None)
            videos = IVVideos(rows)
            if self.backend != selected or read_backend() != selected:
                return (None, None)
            return (videos, {'page': page + 1} if end < total else None)
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return (None, None)

    @public
    def serverSubscribe(self, channelId, name='', on=True):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if native is None:
            return False
        try:
            ok = native.subscribe(channelId, name, on).get('ok')
            if self.backend != selected or read_backend() != selected:
                return False
            if ok:
                self._changed_library(native_invalidated=True)
            return bool(ok)
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False

    @public
    def removeResume(self, videoId):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected or not recommendations.VIDEO_ID.fullmatch(videoId):
            return False
        try:
            result = native.post('/api/p/yt/pos/del', {'ids': [videoId]})
            return read_backend() == selected and bool(result.get('ok'))
        except TubeHausError as error:
            if read_backend() == selected:
                self.logger.error(error, notify=True)
            return False

    @public
    def removeHistory(self, videoId):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if native is None:
            return False
        try:
            result = bool(native.remove_history(videoId).get('ok'))
            return result if self.backend == selected and read_backend() == selected else False
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False

    @public
    def serverExport(self):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        try:
            result = native.get('/api/p/yt/export', params={'format': 'tubehaus'})
            return result if self.backend == selected and read_backend() == selected else None
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return None

    @public
    def serverImport(self, data):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if native is None or not isinstance(data, dict):
            return False
        try:
            result = native.post('/api/p/yt/import', data)
            if self.backend != selected or read_backend() != selected:
                return False
            if isinstance(result, dict) and result.get('ok') is False:
                return False
            if not (data.get('dry') or (isinstance(result, dict) and result.get('dry'))):
                self._changed_library(native_invalidated=True)
            return result
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False


    @public
    def serverCastDevices(self):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        try:
            result = native.get('/api/p/yt/cast/devices')
            return result if self.backend == selected and read_backend() == selected else None
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return None

    @public
    def serverCastSend(self, body):
        selected, native = self.backend, self.native
        if read_backend() != selected:
            return False
        if native is None:
            return False
        try:
            result = bool(native.post('/api/p/yt/cast/send', body).get('ok'))
            return result if self.backend == selected and read_backend() == selected else False
        except TubeHausError as error:
            if self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return False


    @public
    def resourceUrl(self, url):
        return media_url(url)

    @public
    def resourceUrls(self, urls):
        """One IPC call per page, preserving protected artwork through the relay."""
        if not isinstance(urls, list) or len(urls) > 200:
            raise ValueError('Artwork batch exceeds 200 URLs')
        resolved = []
        for url in urls:
            try:
                resolved.append(media_url(url) if isinstance(url, str) else '')
            except ValueError:
                # A malformed image address must not discard the whole page.
                resolved.append('')
        return resolved


    @public
    def serverMusic(self, what, params=None, quiet=False, refresh=False):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        params = dict(params or {})
        query = str(params.get('q') or '').strip()[:200]
        if what == 'search':
            if not query:
                return None
            params['q'] = query
        result = None
        try:
            options = {'refresh': True} if refresh else {}
            result = native.music(what, dict(params, hl=self.__locale__ or 'en', region=self.__region__ or 'US'),
                                  **options)
        except TubeHausError as error:
            if not quiet and what not in ('state', 'search') and self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
        if self.backend != selected or read_backend() != selected:
            return None
        if what == 'search':
            result = result if isinstance(result, dict) and not result.get('error') else None
            native_rows = result.get('songs') if result else None
            songs = [row for row in (native_rows if isinstance(native_rows, list) else ()) if isinstance(row, dict)
                     and isinstance(row.get('id'), str) and recommendations.VIDEO_ID.fullmatch(row['id'])
                     and all(row.get(key) is None or isinstance(row[key], str)
                             for key in ('title', 'artist', 'artistId', 'art'))]
            if not songs:
                results = self.search({'q': query, 'type': 'video'}, notify=False, raw=True)
                if self.backend != selected or read_backend() != selected or (results is None and result is None):
                    return None
                songs = [{'id': row['videoId'], 'title': row.get('title'), 'artist': row.get('author'),
                          'artistId': row.get('authorId'), 'len': row.get('lengthSeconds')}
                         for row in (results or ()) if row.get('type') == 'video' and row.get('videoId')]
            result = dict(result or {}, songs=songs)
        return result

    @public
    def archiveAudio(self, title, video_ids, server_ext='m4a', bitrate=None, target='server'):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return False
        result = native.archive_audio(title, video_ids, server_ext=server_ext, bitrate=bitrate, target=target)
        return result if self.backend == selected and read_backend() == selected else False

    @public
    def videoDownloadFormats(self, video_id):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected or not recommendations.VIDEO_ID.fullmatch(str(video_id)):
            return None
        result = native.get('/api/v1/videos/' + video_id, refresh=True)
        return result if self.backend == selected and read_backend() == selected else None

    @public
    def startVideoDownload(self, payload):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected or not isinstance(payload, dict):
            return False
        result = native.start_video_download(payload)
        return result if self.backend == selected and read_backend() == selected else False

    @public
    def downloadStatus(self, kind, job):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        result = native.download_status(kind, job)
        return result if self.backend == selected and read_backend() == selected else None

    @public
    def downloadFile(self, kind, job, destination):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return False
        result = native.download_to_path(kind, job, destination)
        return result if self.backend == selected and read_backend() == selected else False

    @public
    def downloadCapabilities(self, refresh=False):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        result = native.capabilities(refresh=refresh)
        return result if self.backend == selected and read_backend() == selected else None

    @public
    def serverTopic(self, key='music', quiet=False, region=None, refresh=False):
        selected, native = self.backend, self.native
        if native is None or read_backend() != selected:
            return None
        try:
            result = media_data(native.get('/api/p/yt/topic', params={'key': key, 'hl': self.__locale__ or 'en',
                                'region': region or self.__region__ or 'US'}, refresh=refresh))
            return result if self.backend == selected and read_backend() == selected else None
        except TubeHausError as error:
            if not quiet and self.backend == selected and read_backend() == selected:
                self.logger.error(error, notify=True)
            return None
