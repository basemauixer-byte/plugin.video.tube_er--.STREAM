# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED & OPTIMIZED
#
# Addon: plugin.video.tube_er
# Module: plugin.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

from nuttig.sf_context_style import items as _sf_cm_items, labels as _sf_cm_labels, label as _sf_cm_label
import gc
import time
import json
import random
import re
import requests
from uuid import uuid4
from invidious.backend import read_backend, liked_playlist_id, is_tubehaus

import xbmc
import xbmcvfs
import xbmcgui
from invidious.presentation import get_art, set_video_art, apply_channel_metadata, art_options
from invidious.extract import publication_date
from invidious.artwork import select_video_artwork, resolve_video_artworks
from invidious.resource_proxy import media_url
import xbmcaddon
import xbmcplugin
from invidious.diagnostics import record_event, track_widget
from invidious.search_data import search_rows
from invidious.interface import home_options
from invidious.library_ui import LibraryUI
from invidious.local_library import Cancelled, fetch_snapshot
from invidious.viewtypes import apply_view_mode, directory_view_mode
from invidious.subtitle_listing import directory_subtitles
from invidious import render_context


from invidious.persistence import (
    IVPlaylistPersistence
)

from inputstreamhelper import (
    Helper
)

from invidious.client import (
    IVClient
)

from invidious.cache import (
    IVMemoryCache
)

from invidious.utils import (
    show_notification,
    navigationItem,
    channelsItem,
    newQueryItem,
    settingsItem
)

from nuttig.objects import (
    List
)

from urllib.parse import (
    urlencode,
    parse_qs,
    urlparse
)

from nuttig import (
    localizedString,
    openSettings,
    parseQuery,
    action,
    Plugin,
    getSetting,
    setSetting
)

from sys import (
    argv
)





# --- CACHED GLOBALS

_ICONS_BASE_PATH = None





def get_icons_base_path():

    """
    ICONS : GET
    -- Cache the translated base path to avoid heavy I/O operations per list item.
    """

    global _ICONS_BASE_PATH
    if _ICONS_BASE_PATH is None:
        _ICONS_BASE_PATH = xbmcvfs.translatePath("special://home/addons/plugin.video.tube_er/resources/icons/")
    return _ICONS_BASE_PATH



# Original per-module artwork map (replaced by verified shared paths):
# def get_dynamic_art(art_id, fallback_thumb=None, fallback_fanart=None):
#     base = get_icons_base_path()
#     override_id = "SEARCH" if art_id == "TUBE" else art_id
#
#     thumb = fallback_thumb or f"{base}MAIN--{art_id}.webp"
#     fanart = fallback_fanart or fallback_thumb or f"{base}FANART--DEVELOPMENT.webp"
#     landscape = fallback_fanart or fallback_thumb or f"{base}WIDE--TUBE--{override_id}.webp"
#     poster = fallback_thumb or f"{base}POSTER--TUBE--{override_id}.webp"
#
#     return {
#         "icon": thumb,
#         "thumb": thumb,
#         "poster": poster,
#         "landscape": landscape,
#         "square": thumb,
#         "fanart": fanart,
#         "clearlogo": f"{base}CLEARLOGO--TUBE--{override_id}.webp",
#         "banner": f"{base}BANNER---TUBE.webp"
#     }

def get_dynamic_art(art_id, fallback_thumb=None, fallback_fanart=None):
    return get_art(art_id, fallback_thumb, fallback_fanart)



class InvidiousButton(object):

    def __init__(self, label, url, isFolder=True, context_menu=None, art_id="TUBE"):
        self.label = label
        self.url = url
        self.isFolder = isFolder
        self.context_menu = context_menu
        self.art_id = art_id

    def asItem(self):
        li = xbmcgui.ListItem(self.label)
        # TUBEHAUS :: Text-only menu entries must not fall back to generic artwork.
        # li.setArt(get_dynamic_art(self.art_id))
        if self.art_id is None:
            li.setArt({key: '' for key in ('icon', 'thumb', 'square', 'poster',
                                          'landscape', 'fanart', 'clearlogo', 'banner')})
        else:
            li.setArt(get_dynamic_art(self.art_id))
        info = li.getVideoInfoTag()
        info.setTitle(self.label)
        info.setMediaType("video")
        if self.context_menu: li.addContextMenuItems(_sf_cm_items(self.context_menu))
        return (self.url, li, self.isFolder)



class VideoWrapper:

    def __init__(self, video, plugin_url, *, music=False):
        self.video = video
        self.plugin_url = plugin_url
        self.music = music

    def asItem(self):
        original_url = None
        li = None
        is_folder = False
        title = getattr(self.video, 'title', localizedString(32015))
        v_id = getattr(self.video, 'videoId', None)

        if hasattr(self.video, 'getItem'):
            try: li = self.video.getItem(self.plugin_url)
            except: pass

        if hasattr(self.video, 'asItem') and not li:
            try:
                orig_item = self.video.asItem()
                if isinstance(orig_item, tuple) and len(orig_item) >= 2:
                    original_url = orig_item[0]
                    li = orig_item[1]
                    if len(orig_item) > 2: is_folder = orig_item[2]
            except: pass

        if not hasattr(li, 'getVideoInfoTag'):
            from invidious.items import Video

            li = xbmcgui.ListItem(title)
            if v_id:
                li.addContextMenuItems(_sf_cm_items(Video.video_menus(
                    v_id, getattr(self.video, 'channelId', ''),
                    getattr(self.video, 'channel', getattr(self.video, 'author', '')),
                    title=title)))

        artwork = getattr(self.video, 'videoArtwork', None)
        if artwork is None:
            artwork = select_video_artwork(getattr(self.video, 'thumbnail', None))
        channel = getattr(self.video, 'channel', getattr(self.video, 'author', ''))
        desc = getattr(self.video, 'description', getattr(self.video, 'plot', ''))

        info = li.getVideoInfoTag()
        info.setTitle(title)
        info.setMediaType("video")
        if published := publication_date(getattr(self.video, "published", None)):
            info.setPremiered(published)
            li.setDateTime(published)
        if desc: info.setPlot(desc)
        if channel:
            # info.setDirectors([channel]); info.setStudios([channel])
            apply_channel_metadata(info, channel)

        set_video_art(li, artwork)

        uri = f"{self.plugin_url}?action=play&videoId={v_id}" if v_id else (original_url or getattr(self.video, 'url', self.plugin_url))
        if v_id and self.music:
            uri += '&' + urlencode({'music': 'true', 'music_artist': channel or ''})
            li.setPath(uri)
        li.setProperty('IsPlayable', 'true')
        return (uri, li, is_folder)



class TupleWrapper:
    def __init__(self, item_tuple): self.item_tuple = item_tuple
    def asItem(self): return self.item_tuple


class DirectoryItems(List):
    """Prepared rows with the same metadata contract as native item collections."""
    __ctor__ = None

    def __init__(self, items, *, previous=None, next=None, category=None, content=None):
        super().__init__(items, category=category, content=content)
        self.previous, self.next = previous, next

    def getItems(self, *args, **kwargs):
        return self



class IVPlugin(Plugin):

    def __init__(self, *args, **kwargs):
        super(IVPlugin, self).__init__(*args, **kwargs)
        self.__client__ = IVClient(self.logger)
        self.__search_cache__ = IVMemoryCache()
        self._pending_view = None
        self._directory_url = ''

    def _destroy(self):
        """Clean up references to avoid Kodi Addon memory leaks."""
        self.__client__ = None
        self.__search_cache__ = None

    def _safe_get_str(self, id, default=""):
        try:
            val = getSetting(id)
            return val if val else default
        except: return default

    def _safe_get_int(self, id, default=0):
        try:
            val = getSetting(id)
            return int(float(val)) if val else default
        except: return default

    def _safe_get_float(self, id, default=0.0):
        try:
            val = getSetting(id)
            return float(val) if val else default
        except: return default

    def _safe_get_bool(self, id, default=False):
        try:
            val = getSetting(id)
            return val.lower() == 'true' if val else default
        except: return default

    def _get_timeout(self, default=10):
        timeout = self._safe_get_float("session.timeout", default)
        return int(timeout) if timeout > 0 else default

    def _get_search_results(self, query, page=1, limit=None, silent=False, *, before_fetch=None):
        started = time.perf_counter()
        try:
            cache_enabled = self._safe_get_bool('cache.enabled', True)
            cache_ttl = max(0, self._safe_get_int('cache.ttl.general', 24)) * 3600
            selected = read_backend()
            cache_key = selected.namespace + ':AF3_v5_' + json.dumps([
                selected.api_path, query, page, limit, self._safe_get_str('regional.locale', ''),
                self._safe_get_str('regional.region', '')])
        except Exception as error:
            record_event('search', 'cache', 'error', time.perf_counter() - started, type(error).__name__)
            return None

        def current():
            try:
                return read_backend() == selected
            except Exception:
                return False

        global_cache = {}
        if cache_enabled:
            try:
                raw_cache = json.loads(xbmcgui.Window(10000).getProperty('TubeEr_GlobalSearchCache') or '{}')
                now = time.time()
                if isinstance(raw_cache, dict):
                    for key, value in raw_cache.items():
                        if not isinstance(value, dict):
                            continue
                        saved_at = value.get('saved_at')
                        if type(saved_at) not in (int, float) or not 0 <= now - saved_at < cache_ttl:
                            continue
                        if key == cache_key:
                            try:
                                data = search_rows(value.get('data'))
                            except (TypeError, ValueError, OverflowError):
                                continue
                            if not current(): return None
                            record_event('search', 'cache', 'ready', time.perf_counter() - started)
                            return data
                        # JSON decoding already owns these rows. Validate them
                        # only if a later request actually selects this page.
                        if isinstance(value.get('data'), list):
                            global_cache[key] = value
            except Exception as error:
                record_event('search', 'cache', 'error', time.perf_counter() - started, type(error).__name__)
            try:
                if not current(): return None
                cached = self.__search_cache__.get(cache_key, max_age=cache_ttl)
                if not current(): return None
                if cached is not None:
                    data = search_rows(cached)
                    if not current(): return None
                    record_event('search', 'memory', 'ready', time.perf_counter() - started)
                    return data
            except Exception as error:
                record_event('search', 'memory', 'error', time.perf_counter() - started, type(error).__name__)
        else:
            try:
                xbmcgui.Window(10000).clearProperty('TubeEr_GlobalSearchCache')
            except Exception as error:
                record_event('search', 'cache', 'error', time.perf_counter() - started, type(error).__name__)

        if before_fetch is not None and not before_fetch():
            return None
        if not current(): return None
        try:
            raw_data = self.__client__.rawSearch(query, page, limit, rewrite=False)
            if not current(): return None
            if raw_data is None:
                record_event('search', 'server', 'empty', time.perf_counter() - started)
                return None
            data = search_rows(raw_data)
        except Exception as error:
            record_event('search', 'server', 'error', time.perf_counter() - started, type(error).__name__)
            return None

        if not current(): return None
        if cache_enabled:
            try:
                memory_data = search_rows(data)
                if not current(): return None
                self.__search_cache__.set(cache_key, memory_data, ttl=cache_ttl)
            except Exception as error:
                record_event('search', 'memory', 'error', time.perf_counter() - started, type(error).__name__)
            if not current(): return None
            try:
                global_cache[cache_key] = {'saved_at': time.time(), 'data': data}
                while len(global_cache) > 3:
                    global_cache.pop(next(iter(global_cache)))
                xbmcgui.Window(10000).setProperty('TubeEr_GlobalSearchCache', json.dumps(global_cache))
            except Exception as error:
                record_event('search', 'cache', 'error', time.perf_counter() - started, type(error).__name__)
        if not current(): return None
        record_event('search', 'server', 'ready', time.perf_counter() - started)
        return data

    def _video_artworks(self, videos, *, cancelled=None):
        if cancelled and cancelled():
            return []
        selected = read_backend()
        quality, _, background = art_options()
        artworks = []
        for video in videos:
            prepared = video.get('videoArtwork')
            if not isinstance(prepared, dict) or quality == 'local':
                prepared = select_video_artwork(
                    video.get('videoThumbnails') or video.get('thumbnail'), quality,
                    background=background == 'video')
            artworks.append(prepared)
        if selected.kind != 'tubehaus':
            return [{key: f'https:{url}' if url.startswith('//') else url
                     for key, url in art.items()} for art in artworks]

        def stopped():
            return read_backend() != selected or (cancelled is not None and cancelled())
        try:
            return resolve_video_artworks(artworks, lambda urls: self.__client__.resourceUrls(
                urls, expected_profile=selected.request_token), cancelled=stopped)
        except Exception as error:
            if stopped():
                return []
            xbmc.log('[TUBE.ER search] artwork unavailable: ' + type(error).__name__, xbmc.LOGWARNING)
            return [{} for _ in videos]

    def _update_server_history(self, videoId):
        backend = read_backend()
        if videoId and backend.kind == 'invidious':
            self.__client__.recordWatch(videoId, profile=backend.namespace)

    def addChannels(self): return self.addItem(channelsItem(self.url, action="channels"))

    def addNewQuery(self):
        item = newQueryItem(self.url, action="search", new=True)
        if item:
            self.addItems([item])
            return True
        return False

    def addSettings(self):
        # if self._safe_get_bool("home.settings", True): return self.addItem(settingsItem(self.url, action="settings"))
        if home_options(self._safe_get_str)['settings']:
            return self.addItem(settingsItem(self.url, action="settings"))
        return True

    def addItem(self, item):
        if item:
            try: xbmcplugin.addDirectoryItem(self.__handle__, *item.asItem())
            except: pass
        return True

    def addItems(self, items, *args, **kwargs):
        try:
            if isinstance(items, List):
                items = items.getItems(self.url, *args, **kwargs)
            xbmcplugin.addDirectoryItems(self.__handle__, [item.asItem() for item in items if item])
        except: pass
        return True

    def addNavigation(self, target, items, **kwargs):
        if (nav_data := getattr(items, target, None)): return self.addItem(navigationItem(target, self.url, action=self.__action__, **dict(kwargs, **nav_data)))
        return True

    def _directory_content_type(self, *, widgets=False):
        # Multisearch filters dateless episodes, so return ordinary videos.
        if self.__action__ in ('af3_search', 'home_recommendations', 'resume_widget') or (
                self.__action__ in ('music_recommendations', 'feed') and widgets):
            return 'videos'
        return self._safe_get_str("view.content_type", "videos")

    @directory_subtitles()
    @render_context.directory_items()
    def addDirectory(self, items, *args, **kwargs):
        self.addNavigation("previous", items, **kwargs)
        try: handle_id = int(argv[1])
        except: handle_id = -1

        widgets = str(kwargs.get('widgets', '')).lower() == 'true'
        directory_content = self._directory_content_type(widgets=widgets)
        artwork_options = None
        rendered_content = directory_content
        listed_items = listed_videos = 0
        original_set_content = xbmcplugin.setContent
        original_add_directory_items = xbmcplugin.addDirectoryItems
        original_add_directory_item = xbmcplugin.addDirectoryItem

        def _process_listitem(item):
            nonlocal artwork_options
            try:
                if len(item) >= 2 and isinstance(item[1], xbmcgui.ListItem):
                    url_str = str(item[0]).lower()
                    li = item[1]
                    is_folder = item[2] if len(item) > 2 else False

                    info = li.getVideoInfoTag()
                    label_str = li.getLabel().lower()
                    is_pagination = is_folder and li.getProperty('tubeer.navigation') == 'true'
                    item_action = parse_qs(urlparse(url_str).query).get('action', [''])[0]
                    is_library_action = item_action in {'library_manage', 'server_manage', 'switch_backend', 'tubehaus_radio'}
                    if is_library_action:
                        li.setProperty('IsPlayable', 'false')

                    target_content = directory_content
                    if is_pagination or is_library_action: info.setMediaType("")
                    elif is_folder: info.setMediaType("tvshow" if target_content == "tvshows" else "")
                    else:
                        media_type = "episode" if target_content == "episodes" else "movie" if target_content == "movies" else "video"
                        info.setMediaType(media_type)
                        li.setProperty('IsPlayable', 'true')
                        if media_type == "episode": info.setSeason(1); info.setEpisode(1)

                    art_id = "SEARCH"
                    if "playlist" in url_str: art_id = "PLAYLIST"
                    elif "channel" in url_str: art_id = "CHANNEL"
                    elif "popular" in url_str: art_id = "POPULAR"
                    elif "trending" in url_str: art_id = "TRENDY"
                    elif "history" in url_str: art_id = "HISTORY"
                    elif "sub" in url_str: art_id = "SUBS"
                    elif "settings" in url_str: art_id = "SETTINGS"
                    elif "games" in url_str or "gaming" in url_str: art_id = "GAMES"
                    elif "music" in url_str: art_id = "MUSIC"
                    elif "movie" in url_str: art_id = "MOVIE"
                    elif "nastavení" in label_str or "settings" in label_str: art_id = "SETTINGS"
                    elif "radio" in label_str: art_id = "RADIO"

                    current_thumb = li.getArt("thumb") or ""
                    current_fanart = li.getArt("fanart") or ""
                    # Fill absent slots; preserve custom icons and navigation art.
                    if artwork_options is None:
                        artwork_options = art_options()
                    defaults = get_art(art_id, current_thumb or None, current_fanart or None, options=artwork_options)
                    updates = {key: value for key, value in defaults.items() if not li.getArt(key)}
                    if artwork_options[0] == 'local':
                        # Prepared/cached ListItems can already contain remote art.
                        for key in ('icon', 'thumb', 'square', 'poster', 'landscape', 'fanart', 'clearlogo', 'banner'):
                            current = li.getArt(key)
                            if '://' in current and not current.startswith('special://'):
                                updates[key] = defaults.get(key, '')
                    updates['fanart'] = defaults.get('fanart', '')
                    li.setProperty('fanart_image', updates['fanart'])
                    li.setProperty('extrafanart_1', updates['fanart'])
                    li.setArt(updates)
            except: pass
            return item

        def override_add_directory_items(handle, items_list, *args_func, **kwargs_func):
            nonlocal listed_items, listed_videos, rendered_content
            items_list = list(items_list)
            try:
                folders = sum(1 for i in items_list if len(i) > 2 and i[2])
                base_content = directory_content
                folder_directory = (items_list and folders >= len(items_list) / 2
                                    and base_content in ('episodes', 'movies')
                                    and self.__action__ not in ('search', 'channel_search'))
                content_type = 'tvshows' if folder_directory else base_content
                rendered_content = content_type
                original_set_content(handle, content_type)
                xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
                xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_TITLE)
                xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_DATE)
            except: pass
            processed = [_process_listitem(i) for i in items_list]
            listed_items += len(processed)
            listed_videos += sum(1 for i in processed if not (len(i) > 2 and i[2])
                                 and i[1].getProperty('IsPlayable') == 'true')
            return original_add_directory_items(handle, processed, *args_func, **kwargs_func)

        _has_set_content = False

        def override_add_directory_item(handle, url, listitem, isFolder=False, *args_func, **kwargs_func):
            nonlocal _has_set_content, listed_items, listed_videos, rendered_content
            if not _has_set_content:
                base_content = directory_content
                rendered_content = base_content if not isFolder else 'tvshows'
                original_set_content(handle, rendered_content)
                _has_set_content = True
            _process_listitem((url, listitem, isFolder))
            listed_items += 1
            listed_videos += int(not isFolder and listitem.getProperty('IsPlayable') == 'true')
            return original_add_directory_item(handle, url, listitem, isFolder, *args_func, **kwargs_func)

        def override_set_content(handle, content): pass
        xbmcplugin.setContent = override_set_content
        xbmcplugin.addDirectoryItems = override_add_directory_items
        xbmcplugin.addDirectoryItem = override_add_directory_item

        try:
            wrapped_items = []
            try:
                iterable_items = list(items) if items and hasattr(items, '__iter__') else []
            except:
                iterable_items = []

            for it in iterable_items:
                if it is None: continue
                if isinstance(it, tuple):
                    wrapped_items.append(TupleWrapper(it))
                    continue
                if hasattr(it, 'asItem'):
                    wrapped_items.append(it)
                    continue
                if hasattr(it, 'getItem'):
                    try:
                        li = it.getItem(self.url)
                        if isinstance(li, tuple):
                            wrapped_items.append(TupleWrapper(li))
                        else:
                            try: url_path = li.getPath()
                            except:
                                try: url_path = li.getProperty('path')
                                except: url_path = self.url
                            is_folder = True
                            try:
                                if hasattr(li, 'isFolder'):
                                    val = li.isFolder
                                    if callable(val): val = val()
                                    is_folder = bool(val)
                                else:
                                    if hasattr(li, 'getProperty'):
                                        p = li.getProperty('IsPlayable')
                                        if p and str(p).lower() == 'true':
                                            is_folder = False
                                        else:
                                            try:
                                                parsed = urlparse(url_path)
                                                action_arg = parse_qs(parsed.query).get('action', [None])[0]
                                                if action_arg and action_arg != 'play': is_folder = True
                                                elif action_arg == 'play': is_folder = False
                                            except:
                                                is_folder = getattr(it, 'action', None) is not None and getattr(it, 'action') != 'play'
                            except:
                                is_folder = getattr(it, 'action', None) is not None and getattr(it, 'action') != 'play'
                            wrapped_items.append(TupleWrapper((url_path, li, is_folder)))
                    except:
                        wrapped_items.append(VideoWrapper(it, self.url))
                    continue
                if hasattr(it, 'videoId') or isinstance(it, dict):
                    wrapped_items.append(VideoWrapper(it, self.url))
                    continue
                wrapped_items.append(it)

            items_to_use = DirectoryItems(wrapped_items,
                category=getattr(items, 'category', None), content=getattr(items, 'content', None))
            res = super(IVPlugin, self).addDirectory(items_to_use, *args)
            self.__content__ = rendered_content
            try:
                view_id, section_override = directory_view_mode(
                    self._safe_get_str, self.__action__, query=kwargs.get('q'),
                    playlist_id=kwargs.get('playlistId'), music_kind=kwargs.get('music_kind'))
                if (not widgets and self.__action__ != 'af3_search'
                        and ((section_override and listed_items > 0) or listed_videos > listed_items / 2)):
                    self._pending_view = view_id
            except: pass
        finally:
            xbmcplugin.setContent = original_set_content
            xbmcplugin.addDirectoryItems = original_add_directory_items
            xbmcplugin.addDirectoryItem = original_add_directory_item

        self.addNavigation("next", items, **kwargs)
        return True if res is None else res

    def endDirectory(self, success, updateListing=False, cacheToDisc=True):
        view_id, self._pending_view = self._pending_view, None
        view_id = str(view_id or '').strip()
        apply_view = (success and self._directory_url and view_id.isascii()
                      and view_id.isdecimal() and view_id.strip('0'))
        previous = xbmc.getInfoLabel('Container.FolderPath') if apply_view else ''
        super().endDirectory(success, updateListing, cacheToDisc)
        if not apply_view:
            return
        try:
            def apply():
                return apply_view_mode(view_id, plugin_url=self._directory_url, match_query=True)

            if apply() or not xbmc.getCondVisibility('Window.IsActive(videos)'):
                return
            monitor = xbmc.Monitor()
            # Kodi installs the completed listing on the GUI thread.
            for _ in range(6):
                if xbmc.getInfoLabel('Container.FolderPath') != previous:
                    apply()
                    return
                if monitor.waitForAbort(0.025):
                    return
                if apply() or not xbmc.getCondVisibility('Window.IsActive(videos)'):
                    return
        except (ValueError, RuntimeError):
            self.logger.warning('AF3 :: VIEW MODE UNAVAILABLE')

    def get_instance_url(self):
        return read_backend().url

    @action(category=30514)
    def liked_playlist(self, **kwargs):
        playlist_id = liked_playlist_id()
        if not playlist_id:
            show_notification("[ NENÍ NASTAVEN PLAYLIST PRO ULOŽENÍ ... ]", is_error=True)
            return False
        kwargs["playlistId"] = playlist_id
        return self._render_playlist(**kwargs)

    @action()
    def playlist(self, **kwargs):
        return self._render_playlist(**kwargs)

    def _render_playlist(self, **kwargs):
        if "index" in kwargs: self.__updateListing__ = True
        limit = self._safe_get_int("playlist.limit", 25)
        kwargs["index"] = int(kwargs.get("index", 0))
        kwargs["limit"] = limit
        query = dict(kwargs)
        music = str(query.pop('music', '')).lower() == 'true'
        result = self.__client__.playlist(**query)
        if result is None: return False

        if isinstance(result, tuple):
            raw_items = result[0] if result else []; next_page = result[1] if len(result) > 1 else None; category = result[2] if len(result) > 2 else None
        else:
            raw_items = result
            next_page, category = getattr(result, 'next', None), getattr(result, 'category', None)

        if not isinstance(raw_items, list):
            if isinstance(raw_items, dict): raw_items = raw_items.get('videos', raw_items.get('items', []))
            elif hasattr(raw_items, 'videos'): raw_items = raw_items.videos
            elif hasattr(raw_items, 'items'): raw_items = raw_items.items
            else:
                try: raw_items = list(raw_items)
                except: raw_items = []

        final_items = []
        if isinstance(raw_items, list):
            for item in raw_items:
                if isinstance(item, tuple): final_items.append(TupleWrapper(item))
                elif hasattr(item, 'videoId') or hasattr(item, 'getItem') or hasattr(item, 'asItem'):
                    final_items.append(VideoWrapper(item, self.url, music=music))
                else: final_items.append(item)
        final_items = [item for item in final_items if item is not None]
        entries = DirectoryItems(final_items, next=next_page, category=category,
            previous=getattr(result, 'previous', None), content=getattr(result, 'content', 'videos'))
        return self.addDirectory(entries, **kwargs)

    def _create_listitem_for_video(self, item, artwork=None, tubehaus_origin=None):
        from invidious.items import Video

        v_id = getattr(item, 'videoId', None) if hasattr(item, 'videoId') else item.get('videoId')
        title = getattr(item, 'title', None) if hasattr(item, 'title') else item.get('title')
        if not isinstance(title, str) or not title.strip():
            title = render_context.value(('generated_queue', 'untitled'), lambda: localizedString(32020))
        channel = getattr(item, 'channel', getattr(item, 'author', '')) if hasattr(item, 'channel') or hasattr(item, 'author') else item.get('author', '')
        desc = getattr(item, 'description', '') if hasattr(item, 'description') else item.get('description', '')

        if artwork is None:
            artwork = {role: media_url(url) for role, url in select_video_artwork(
                item.get('videoThumbnails') or item.get('thumbnail')).items()}

        li = xbmcgui.ListItem(title, offscreen=True)
        parameters = {'action': 'play', 'videoId': v_id}
        if item.get('music'):
            parameters.update(music='true', music_artist=channel or '')
        if item.get('music_radio'):
            parameters['music_radio'] = item['music_radio']
        if tubehaus_origin:
            parameters['tubehaus_origin'] = tubehaus_origin
        li.setPath(f"{self.url}?{urlencode(parameters)}")
        li.setProperty('IsPlayable', 'true')
        li.addContextMenuItems(_sf_cm_items(
            Video.video_menus(v_id, item.get('channelId') or item.get('authorId'), channel, title=title, resume=self.__action__ == 'resume_widget')))
        info = li.getVideoInfoTag()
        info.setTitle(title)
        info.setMediaType("video")
        if desc: info.setPlot(desc)
        if channel:
            # info.setDirectors([channel]); info.setStudios([channel])
            apply_channel_metadata(info, channel)
        set_video_art(li, artwork)
        return li

    @render_context.directory_items()
    def _play_generated_playlist(self, play_list, *, cancelled=None, profile=None, queue=False, tubehaus_origin=None):
        if not play_list:
            if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False

        if cancelled and cancelled():
            return False
        artworks = self._video_artworks(play_list, cancelled=cancelled)
        if len(artworks) != len(play_list):
            return False
        prepared = []
        for item, artwork in zip(play_list, artworks):
            if cancelled and cancelled():
                return False
            entry = self._create_listitem_for_video(item, artwork, tubehaus_origin)
            prepared.append((entry.getPath(), entry))
        if ((cancelled and cancelled()) or
                (profile is not None and read_backend().namespace != profile)):
            return False
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        if queue:
            player = xbmc.Player()
            start = not player.isPlaying()
            if start:
                playlist.clear()
            for uri, item in prepared:
                playlist.add(uri, item)
            if start:
                player.play(playlist)
            return True

        first_uri, first_li = prepared[0]

        if self.__handle__ < 0:
            playlist.clear()
            playlist.add(first_uri, first_li)

        for uri, li in prepared[1:]:
            playlist.add(uri, li)

        if self.__handle__ >= 0:
            xbmcplugin.setResolvedUrl(self.__handle__, True, first_li)
        else:
            xbmc.Player().play(playlist)
        return True

    def _matches_shared_origin(self, backend, origin):
        if not origin:
            return True
        from urllib.parse import urlsplit

        def origin_key(value):
            parsed = urlsplit(value)
            return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80)

        try:
            if backend.kind == 'tubehaus' and origin_key(backend.url) == origin_key(origin):
                return True
        except ValueError:
            pass
        show_notification(localizedString(49979), is_error=True)
        return False

    @action(directory=False)
    def play_channel(self, channelId=None, limit=100, queue=False, tubehaus_origin=None, **kwargs):
        backend = read_backend()
        valid_id = isinstance(channelId, str) and re.fullmatch(r'UC[A-Za-z0-9_-]{22}', channelId)
        if not valid_id or not self._matches_shared_origin(backend, tubehaus_origin):
            if self.__handle__ >= 0:
                xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False
        try:
            maximum = max(1, min(1000, int(limit)))
            options = {'channelId': channelId, 'expected_profile': backend.request_token}
            items, seen = [], set()
            for _ in range(100):
                if read_backend() != backend:
                    return False
                page, next_page, _ = self.__client__.rawChannelVideos(**options) or (None, None, None)
                if not page:
                    break
                items.extend(page)
                continuation = (next_page or {}).get('continuation')
                if len(items) >= maximum or not continuation or continuation in seen:
                    break
                seen.add(continuation)
                options['continuation'] = continuation
            if items:
                return self._play_generated_playlist(
                    items[:maximum], profile=backend.namespace, queue=str(queue).lower() == 'true',
                    tubehaus_origin=tubehaus_origin)
        except Exception as error:
            self.logger.warning(f"CHANNEL VIDEOS UNAVAILABLE ({type(error).__name__})")
        if self.__handle__ >= 0:
            xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
        return False

    @action(directory=False)
    def play_playlist(self, playlistId=None, shuffle=False, queue=False, limit=None, tubehaus_origin=None, **kwargs):
        if not playlistId: playlistId = self._safe_get_str("tubehaus.play_playlist_id" if is_tubehaus() else "play_playlist_id")
        if not playlistId:
            if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False

        backend = read_backend()
        if not self._matches_shared_origin(backend, tubehaus_origin):
            if self.__handle__ >= 0:
                xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False
        profile = backend.namespace
        progress = None
        try:
            maximum = max(1, min(1000, int(limit))) if limit is not None else None
            progress = xbmcgui.DialogProgress()
            progress.create(localizedString(60208), localizedString(46118))
            cancelled = lambda: progress.iscanceled() or read_backend() != backend
            if cancelled(): raise Cancelled()
            if playlistId.startswith('RD'):
                # Automatic mixes have no finite snapshot; retain their current batch.
                result = self.__client__.playlist(playlistId=playlistId, index=0,
                    limit=self._safe_get_int("playlist.limit", 25), expected_profile=backend.request_token)
                items = result[0] if isinstance(result, tuple) and result else result
                if isinstance(items, dict): items = items.get('videos', items.get('items', []))
                elif not isinstance(items, list):
                    if hasattr(items, 'videos'): items = items.videos
                    elif hasattr(items, 'items'): items = items.items
                items = list(items or [])[:maximum]
            else:
                private = playlistId.startswith(('HP', 'IVPL')) or playlistId in ('likes', 'wl', 'dislikes')
                snapshot = fetch_snapshot(
                    lambda index: self.__client__.rawPlaylist(playlistId, index=index,
                        limit=10000 if private else 100, fallback=not private,
                        expected_profile=backend.request_token),
                    cancelled=cancelled, preserve_metadata=True, max_items=maximum,
                    progress=lambda count, total: progress.update(min(100, int(100*count/max(1, total))),
                        localizedString(46119).format(count, total)))
                items = snapshot['videos']
            if cancelled(): raise Cancelled()
            if not items:
                xbmcgui.Dialog().ok(localizedString(32016), localizedString(32017))
            else:
                if str(shuffle).lower() == 'true': random.shuffle(items)
                success = self._play_generated_playlist(
                    items, cancelled=cancelled, profile=profile, queue=str(queue).lower() == 'true',
                    tubehaus_origin=tubehaus_origin)
                if success: return True
        except Cancelled:
            pass
        except Exception as error:
            if read_backend() == backend and not (progress is not None and progress.iscanceled()):
                self.logger.error(f"PLAYLIST LOAD FAILED: {type(error).__name__}")
                show_notification(localizedString(46166), is_error=True)
        finally:
            if progress is not None: progress.close()
        if self.__handle__ >= 0:
            xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
        return False

    @action(directory=False)
    def set_radio_style_dialog(self, **kwargs):
        kb = xbmcgui.Dialog().input(localizedString(49511), defaultt=self._safe_get_str("random.style", "lofi"))
        if kb:
            try: setSetting("random.style", kb)
            except: pass
            xbmc.executebuiltin("Container.Refresh")
        return True

    def _cache_generated_playlist(self, name, videos, *, backend=None):
        if not self._safe_get_bool("playlist.cache.enabled", True):
            return
        try:
            backend = backend or read_backend()
            if read_backend() != backend:
                return
            # Optional radio data must not slow unrelated directories or fail playback.
            cache = IVPlaylistPersistence()
            if read_backend() != backend:
                return
            rows, fallback_title = [], None
            for video in videos:
                identifier = video.get("videoId")
                if not identifier:
                    continue
                title = video.get("title")
                if "title" not in video:
                    if fallback_title is None:
                        fallback_title = localizedString(32020)
                    title = fallback_title
                rows.append({"title": title, "id": identifier})
            if read_backend() == backend:
                cache.save_playlist(name, rows)
        except Exception as error:
            try:
                current = backend is None or read_backend() == backend
            except Exception:
                current = False
            if current:
                self.logger.error(f"RADIO CACHE WRITE FAILED: {type(error).__name__}")

    @action(directory=False)
    def cached_radio(self, **kwargs):
        if not self._safe_get_bool("playlist.cache.enabled", True):
            show_notification(localizedString(46162))
            return False
        backend = read_backend()
        try:
            cache = IVPlaylistPersistence()
            if read_backend() != backend:
                return False
            names = sorted(cache.get_all_playlists(), key=lambda name: cache[name].get('timestamp', 0), reverse=True)
            if read_backend() != backend:
                return False
            if not names:
                show_notification(localizedString(46161))
                return False
            labels = []
            for name in names:
                data = cache[name]
                videos = data.get('videos') or []
                title = videos[0].get('title') if videos else localizedString(46160)
                labels.append(localizedString(46163).format(title=title or name, count=len(videos),
                    date=time.strftime('%Y-%m-%d %H:%M', time.localtime(data.get('timestamp', 0)))))
            if read_backend() != backend:
                return False
            selected = xbmcgui.Dialog().select(localizedString(46160), labels)
            if selected < 0 or read_backend() != backend:
                return False
            rows = []
            for video in cache.get_playlist(names[selected]) or []:
                identifier = video.get('id') if isinstance(video, dict) else None
                if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', identifier):
                    raise ValueError('Invalid cached video ID')
                rows.append({'videoId': identifier, 'title': video.get('title') or identifier})
            if read_backend() != backend:
                return False
            if not rows:
                show_notification(localizedString(46161))
                return False
        except Exception as error:
            if read_backend() == backend:
                self.logger.error(f"RADIO CACHE READ FAILED: {type(error).__name__}")
                show_notification(localizedString(46164), is_error=True)
            return False
        return self._play_generated_playlist(rows, profile=backend.namespace,
            cancelled=lambda: read_backend() != backend)

    @action(directory=False)
    def gen_playlist(self, mode="settings", **kwargs):
        backend = read_backend()
        def cancelled():
            try: return read_backend() != backend
            except Exception: return True
        if mode == "pool":
            styles = [s.strip() for s in self._safe_get_str("random.pool.styles", "ROCK,DNB,LOFI").split(",") if s.strip()]
            if not styles:
                if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
                return False
            base_query = random.choice(styles)
        else:
            raw_style = self._safe_get_str("random.style", "lofi")
            if "," in raw_style:
                styles = [s.strip() for s in raw_style.split(",") if s.strip()]
                base_query = random.choice(styles) if styles else "lofi"
            else:
                base_query = raw_style

        music_suffixes = ["official video", "official audio", "topic", "lyrics", "full song", "remix", "mix"]
        query = f"{base_query} {random.choice(music_suffixes)}"

        limit = self._safe_get_int("random.limit", 25)
        page = random.randint(1, 15)
        if cancelled():
            return False
        data = self._get_search_results(query, page=page)
        if cancelled():
            return False

        if not data:
            if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False

        banned_words = ["react", "reaction", "interview", "review", "podcast", "tutorial", "vlog", "karaoke", "how to", "behind the scenes", "making of", "commentary", "news"]

        filtered_data = []
        for v in data:
            title_lower = v.get("title", "").lower()
            author_lower = v.get("author", "").lower()

            if any(b in title_lower for b in banned_words) or any(b in author_lower for b in banned_words):
                continue

            length = v.get("lengthSeconds", 0)
            if length > 0:
                if length < 60:
                    continue
                if "mix" not in base_query.lower() and "set" not in base_query.lower():
                    if length > 1800:
                        continue

            filtered_data.append(v)

        if len(filtered_data) < 3:
            filtered_data = data

        random.shuffle(filtered_data)

        play_list = filtered_data[:limit]
        success = self._play_generated_playlist(play_list, profile=backend.namespace,
            cancelled=cancelled)
        if success and not cancelled():
            show_notification(f"[COLOR orange]RADIO[/COLOR]   [UPPERCASE][   STYLE  :  [COLOR red]{base_query}[/COLOR]   |   ITEM : {len(play_list)}   |   PAGE {page}   ][/UPPERCASE]", time=5000)
            cache_id = f"radio_pool_{base_query}_{page}_{int(time.time())}"
            self._cache_generated_playlist(cache_id, play_list, backend=backend)
        return success

    @action(directory=False)
    def radio_from_video(self, videoId=None, _attempts=0, **kwargs):
        backend = read_backend()
        def cancelled():
            try: return read_backend() != backend
            except Exception: return True
        if not videoId and xbmc.Player().isPlayingVideo():
            for path in [xbmc.Player().getPlayingFile(), xbmc.getInfoLabel('Player.Filenameandpath')]:
                if path and "videoId=" in path:
                    try:
                        videoId = parse_qs(path.split('?')[-1]).get("videoId", [None])[0]
                        if videoId: break
                    except: pass
            if cancelled():
                return False
            if videoId: show_notification(f"[COLOR limegreen]INFO[/COLOR]  [ ANALYZING VIDEO-ID  : {videoId} ]", time=4000)

        if cancelled():
            return False
        if not videoId:
            if _attempts >= 2:
                if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
                return False
            videoId = xbmcgui.Dialog().input(localizedString(49540), defaultt="")
            if cancelled():
                return False
            if not videoId and xbmc.Player().isPlayingVideo():
                if cancelled():
                    return False
                return self.radio_from_video(_attempts=_attempts + 1)

        if not videoId:
            if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False

        try:
            if cancelled():
                return False
            rec = (self.__client__.rawVideo(videoId, expected_profile=backend.request_token) or {}).get("recommendedVideos", [])
            if cancelled():
                return False
            if not rec:
                if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
                return False
            success = self._play_generated_playlist(rec, profile=backend.namespace,
                cancelled=cancelled)
            if success and not cancelled():
                self._cache_generated_playlist(f"radio_{videoId}", rec, backend=backend)
            return success
        except:
            if self.__handle__ >= 0: xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False

    def playItem(self, item, manifestType, mimeType=None, language=None, headers=None, params=None):
        if item:
            if hasattr(item, 'getPath') and item.getPath(): item.setPath(item.getPath())
            if manifestType and Helper(manifestType).check_inputstream():
                item.setProperty("inputstream", "inputstream.adaptive")
                item.setProperty("inputstream.adaptive.manifest_type", manifestType)
                item.setProperty("inputstream.adaptive.play_timeshift_buffer", "true")
                if headers and isinstance(headers, dict):
                    item.setProperty("inputstream.adaptive.manifest_headers", urlencode(headers))
                    item.setProperty("inputstream.adaptive.stream_headers", urlencode(headers))
                if params and isinstance(params, dict): item.setProperty("inputstream.adaptive.manifest_params", urlencode(params))
            else:
                item.setProperty('inputstream', '')
                item.setProperty('inputstream.adaptive.manifest_type', '')

            result = super(IVPlugin, self).playItem(item, mimeType=mimeType)
            if result:
                try:
                    from invidious.subtitle_activation import activate_later
                    activate_later(item)
                except Exception as error:
                    xbmc.log('[TUBE.ER subtitles] ' + type(error).__name__, xbmc.LOGWARNING)
            return result
        return False

    @action(content='songs', cacheToDisc=False)
    def connect_queue(self, tracks='', offset='0', **kwargs):
        from invidious.connect_queue import queue_rows
        result = queue_rows(self.url, tracks, offset)
        if not result:
            xbmc.log('[TUBE.ER Connect audio] No valid HTTP audio queue; check service', xbmc.LOGWARNING)
            return False
        return xbmcplugin.addDirectoryItems(self.__handle__, result, len(result))

    @action(content='songs', cacheToDisc=False)
    def connect_music(self, **kwargs):
        from invidious.connect_ui import browse
        result = browse(self.url, **{k: v for k, v in kwargs.items() if k in ('kind', 'id', 'shelf', 'index', 'q', 'route')})
        return xbmcplugin.addDirectoryItems(self.__handle__, result, len(result))

    @action(directory=False)
    def connect_play(self, **kwargs):
        from invidious.connect_player import play
        return play(self.url, self.__handle__, kwargs)

    @action(directory=False)
    def connect_audio(self, videoId='', **kwargs):
        """Resolve a music playlist item without changing the configured account."""
        success = False
        item = xbmcgui.ListItem(offscreen=True)
        try:
            selected = read_backend()
            if selected.kind != 'tubehaus' or not re.fullmatch(r'[A-Za-z0-9_-]{11}', str(videoId)):
                return False
            result = self.__client__.connectAudio(str(videoId))
            if not result or not result.get('url') or read_backend() != selected:
                return False
            from invidious.connect_ui import item as music_item, tracks as normalize
            title = result['title'] or str(kwargs.get('title') or videoId)
            artist = str(kwargs.get('artist') or result['artist'])
            song = normalize([{'id': videoId, 'title': title, 'artist': artist, 'len': result['duration'] or kwargs.get('len')}])[0]
            item = music_item(song, result['url'], playback=True)
            item.setMimeType(result['mime'])
            success = True
            return True
        except Exception as error:
            xbmc.log('[TUBE.ER Connect audio] ' + type(error).__name__, xbmc.LOGWARNING)
            return False
        finally:
            if self.__handle__ >= 0:
                xbmcplugin.setResolvedUrl(self.__handle__, success, item)

    @action()
    def play(self, **kwargs):
        # TUBEHAUS :: Strip request identity before the existing resolver.
        tubehaus_request = kwargs.pop("tubehaus_request", None)
        playback_backend = read_backend()
        kwargs.pop('resume_profile', None)  # Old saved widget links.
        kwargs.pop('resume_start', None)  # Old saved widget links.
        kwargs.pop('resume_total', None)
        if not self._matches_shared_origin(playback_backend, kwargs.pop('tubehaus_origin', None)):
            if self.__handle__ >= 0:
                xbmcplugin.setResolvedUrl(self.__handle__, False, xbmcgui.ListItem())
            return False
        videoId = kwargs.get("videoId")
        music = str(kwargs.pop('music', '')).lower() == 'true'
        music_artist = str(kwargs.pop('music_artist', '') or '')
        music_radio = kwargs.pop('music_radio', '')
        is_fallback = kwargs.pop("is_fallback", False)
        if videoId and not is_fallback and self._safe_get_bool("history.sync.enabled", True):
            self._update_server_history(videoId)

        try:
            args, kwargs_play = self.__client__.video(sb=self._safe_get_bool("features.sponsorblock", True), **kwargs)
            if not args or not args[0].getPath(): raise Exception("WARNING  ::  URL streamu chybí nebo je neplatné ...")
            # TUBEHAUS :: Correlate this resolved item with its cast request only.
            if read_backend() != playback_backend:
                return False
            args[0].getVideoInfoTag().setUniqueID(videoId, 'tubeer.video')
            args[0].getVideoInfoTag().setUniqueID(playback_backend.namespace, 'tubeer.profile')
            args[0].getVideoInfoTag().setUniqueID(uuid4().hex, 'tubeer.playback')
            if music_radio and music and not is_fallback:
                args[0].getVideoInfoTag().setUniqueID(music_radio, 'tubeer.radio')
            if tubehaus_request:
                from tubehaus_bridge import mark_item
                mark_item(args[0], tubehaus_request, videoId)
            played = self.playItem(*args, **kwargs_play)
            if played and music and not is_fallback and playback_backend.kind == 'tubehaus':
                try:
                    from invidious.music_ui import remember_music
                    info = args[0].getVideoInfoTag()
                    remember_music(playback_backend, {'id': videoId, 'title': info.getTitle(),
                                                     'artist': music_artist, 'len': info.getDuration()})
                except Exception as error:
                    xbmc.log('[TUBE.ER music history] ' + type(error).__name__, xbmc.LOGWARNING)
            return played
        except Exception as e:
            try: handle = int(argv[1])
            except: handle = -1

            if not is_fallback and not (videoId and playback_backend.kind == 'tubehaus'):
                norm_title = xbmc.getInfoLabel('Window(home).Property(TMDbHelper.ListItem.Title)') or xbmc.getInfoLabel('ListItem.Title') or xbmc.getInfoLabel('ListItem.OriginalTitle')
                if norm_title:
                    show_notification(f"[COLOR limegreen]RESCUE[/COLOR]  [ HLEDÁM NÁHRADU  : {norm_title} ]", time=3000)
                    try:
                        data = self._get_search_results(norm_title, page=1)
                        if data:
                            for v in data:
                                if v.get("videoId") and v.get("videoId") != videoId:
                                    kwargs["videoId"] = v.get("videoId")
                                    kwargs["is_fallback"] = True
                                    return self.play(**kwargs)
                    except: pass
            show_notification("[COLOR limegreen]WARNING[/COLOR]  [ VIDEO NENÍ DOSTUPNÉ, PŘESKAKUJI NA DALŠÍ POLOŽKU ... ]", is_error=True, time=2500)
            if handle >= 0: xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            return False

    @action(category=30000, cacheToDisc=False)
    def home(self, **kwargs):
        options = home_options(self._safe_get_str)
        backend = read_backend()
        show_menu_art = self._safe_get_bool('home.menu_art', True)

        def menu_art(art_id):
            return art_id if show_menu_art else None

        if options['profile'] != 'widgets':
            if self._safe_get_bool('home.server_switch', False):
                self.addItem(InvidiousButton(localizedString(49972).format(backend.label),
                    self.url + '?action=switch_backend', isFolder=False, art_id=menu_art('SETTINGS')))
            if self._safe_get_bool('home.server_management', False):
                self.addItem(InvidiousButton(localizedString(49973),
                    self.url + '?action=server_manage', isFolder=False, art_id=menu_art('SETTINGS')))
            if backend.kind == 'tubehaus':
                self.addItem(InvidiousButton(localizedString(49960),
                    self.url + '?action=tubehaus_music', art_id=menu_art('MUSIC')))
                self.addItem(InvidiousButton(localizedString(56243),
                    self.url + '?action=connect_music', art_id=menu_art('MUSIC')))
        raw_style = self._safe_get_str("random.style", "rock chill")
        my_style = "STYLES MIX" if "," in raw_style else raw_style

        def add_radio_button(label, action, context_menu=None):
            self.addItem(InvidiousButton(label, f"{self.url}?{action}", isFolder=False,
                context_menu=context_menu, art_id=menu_art('RADIO')))

        # Previously these three radio entries were always appended, regardless
        # of menu visibility. Presets overlay choices without rewriting them.
        if options['radio']:
            saved_radio_cm = [(localizedString(46160), f"RunPlugin({self.url}?action=cached_radio)")]
            radio_styles_cm = [(localizedString(60213), f"RunPlugin({self.url}?action=set_radio_style_dialog)")] + saved_radio_cm
            add_radio_button(localizedString(49555).format(my_style.upper()), "action=gen_playlist&mode=settings", context_menu=radio_styles_cm)
            add_radio_button(localizedString(49556), "action=radio_from_video", context_menu=saved_radio_cm)
            add_radio_button(localizedString(49557), "action=gen_playlist&mode=pool", context_menu=saved_radio_cm)
        # TUBEHAUS :: Watch later follows the complete radio block, even when radio is hidden.
        if options['profile'] != 'widgets' and backend.kind == 'tubehaus':
            self.addItem(InvidiousButton(localizedString(49975),
                self.url + '?action=playlist&playlistId=wl', art_id=menu_art('LATER')))
            self.addItem(InvidiousButton(localizedString(49995),
                self.url + '?action=home_recommendations', art_id=menu_art('RECOMMEND')))
        if options['music']:
            self.addItem(InvidiousButton(f"[COLOR white]|[/COLOR][COLOR orange]►[/COLOR][COLOR white][B]  {localizedString(45909)}[/B][/COLOR]",
                f"{self.url}?action=trending&type=music", art_id=menu_art('MUSIC')))

        if options['profile'] != 'widgets' and (options['profile'] != 'custom' or
                self._safe_get_bool('home.local_library', True)):
            self.addItem(InvidiousButton(f"[COLOR white]|[/COLOR][COLOR orange]►[/COLOR][COLOR white][B]  {(localizedString(46133) or localizedString(46100))}[/B][/COLOR]",
                f"{self.url}?action=local_playlists", art_id=menu_art('LIBRARY')))

        # Old truthiness test rejected intentionally empty menus:
        # if (items := self.__client__.home()):
        #     if self.addDirectory(items): return self.addSettings()
        # Widgets-only does not even contact the client/instance selector.
        items = [] if options['profile'] == 'widgets' else self.__client__.home()
        if items is None:
            if options['profile'] == 'custom':
                return False
            # Preset navigation keeps a settings escape even if the instance
            # selector was cancelled or the client could not return a menu.
            items = []
        if self.addDirectory(items):
            return self.addSettings()
        return False

    @track_widget('feed', require_widgets=True)
    @action(category=30100, cacheToDisc=False)
    def feed(self, **kwargs):
        if "page" in kwargs: self.__updateListing__ = True
        page = kwargs["page"] = int(kwargs.get("page", 1))
        if str(kwargs.pop('widgets', '')).lower() == 'true':
            try:
                limit = min(40, max(1, int(kwargs.get('limit', 12))))
            except (TypeError, ValueError):
                limit = 12
            items = self.__client__.feed(limit=limit, page=max(1, page))
            return items is not None and self.addDirectory(list(items), widgets=True)
        if (items := self.__client__.feed(**kwargs)) is None: return False
        if page == 1: self.addChannels()
        return self.addDirectory(items, **kwargs)

    def _directory_view(self, client_method, **kwargs):
        if (items := getattr(self.__client__, client_method)(**kwargs)) is not None:
            return self.addDirectory(items, **kwargs)
        return False

    @action(category=30200)
    def popular(self, **kwargs): return self._directory_view("popular", **kwargs)

    @action(category=30300)
    def trending(self, **kwargs):
        if not kwargs.get("type"):
            items = self.__client__.trending(**kwargs)
            if items is None:
                return False
            folders = self.__client__.trending(folders=True)
            all_items = []
            if folders: all_items.extend(list(folders))
            if items: all_items.extend(list(items))
            return self.addDirectory(all_items, **kwargs)
        return self._directory_view("trending", **kwargs)

    @action(category=30505, cacheToDisc=False)
    def watch_history(self, **kwargs): return self._directory_view("watch_history", **kwargs)

    @action(category=30504, cacheToDisc=False)
    def user_playlists(self, **kwargs): return self._directory_view("user_playlists", **kwargs)

    @action(category=30120, cacheToDisc=False)
    def subscriptions(self, **kwargs): return self._directory_view("subscriptions", **kwargs)

    @action(category=30111)
    def channels(self, **kwargs): return self.addDirectory(self.__client__.channels(), **kwargs)

    @action(category=137)
    def search(self, **kwargs):
        if not kwargs:
            history_items = self.__client__.history()
            new_item = newQueryItem(self.url, action="search", new=True)
            items = []
            if new_item:
                try: items.append((new_item.getPath(), new_item, True))
                except: items.append(new_item)
            if history_items:
                try: items.extend(list(history_items))
                except: items.append(history_items)
            if items:
                return self.addDirectory(items)
            return False
        query = self.__client__.query() if "new" in kwargs else kwargs
        if query:
            if "page" in query: self.__updateListing__ = True
            query["page"] = int(query.get("page", 1))
            limit_val = self._safe_get_int("search.limit", 20)
            if limit_val > 0: query["limit"] = limit_val
            if (results := self.__client__.search(query)) is not None:
                query.pop('refresh', None)
                return self.addDirectory(results, **query)
        return False

    @action(directory=False)
    def show_full_title(self, title='', **kwargs):
        if not title:
            return False
        xbmcgui.Dialog().textviewer(localizedString(50015), str(title), usemono=False)
        return True

    @action(directory=False)
    def settings(self, **kwargs):
        openSettings()
        return True

    @action(directory=False)
    def channel_search_prompt(self, channelId='', channel='', **kwargs):
        if not channelId:
            return False
        backend = read_backend()
        query = xbmcgui.Dialog().input(localizedString(46172).format(channel or channelId))
        query = query.strip() if isinstance(query, str) else ''
        if not query or read_backend() != backend:
            return True
        target = self.url + '?' + urlencode({'action': 'channel_search', 'channelId': channelId,
                                             'channel': channel, 'q': query})
        xbmc.executebuiltin('Container.Update(' + target + ')')
        return True

    @action(category=46171, cacheToDisc=False)
    def channel_search(self, channelId='', q='', page=1, channel='', **kwargs):
        try:
            page = int(page)
        except (ValueError, TypeError, OverflowError):
            return False
        if not channelId or not isinstance(q, str) or not q.strip() or not 1 <= page <= 20:
            return False
        backend = read_backend()
        results = self.__client__.channel_search(channelId, q.strip(), page=page, channel=channel,
                                                 refresh=kwargs.pop('refresh', False))
        if read_backend() != backend:
            return False
        if results is None:
            show_notification(localizedString(46173), is_error=True)
            return False
        if page > 1:
            self.__updateListing__ = True
        return self.addDirectory(results, channelId=channelId, channel=channel, q=q.strip(), page=page, **kwargs)

    @action()
    def channel(self, **kwargs):
        if ("continuation" in kwargs): self.__updateListing__ = True
        items = self.__client__.tab('videos', **kwargs)
        if items is None:
            return False
        if not kwargs.get('continuation'):
            tabs = self.__client__.tabs(**kwargs)
            if tabs and not self.addItems(tabs):
                return False
        return self.addDirectory(items, **kwargs)

    @action(category=137, cacheToDisc=False)
    def af3_search(self, **kwargs):
        query = kwargs.get("q") or kwargs.get("query", "")

        try:
            selected = read_backend()
            window = xbmcgui.Window(10000)
            current_token = str(time.time()) + str(random.random())
            window.setProperty("TubeEr_AF3_Search_Token", current_token)

            if len(query.strip()) < 3: return self.addDirectory([])

            monitor = xbmc.Monitor()
            def current():
                return (not monitor.abortRequested()
                        and window.getProperty("TubeEr_AF3_Search_Token") == current_token
                        and read_backend() == selected)

            def wait_before_fetch():
                if not current():
                    return False
                search_delay = max(0, min(5000, self._safe_get_int("af3.search.delay", 600)))
                for _ in range(search_delay // 50):
                    if monitor.waitForAbort(0.05) or not current():
                        return False
                return True

            if not current(): return self.addDirectory([])
            af3_limit = max(5, min(20, self._safe_get_int("af3.search.limit", 10)))
            page = max(1, int(kwargs.get("page", 1)))
            offset = max(0, int(kwargs.get("offset", 0)))
            data = self._get_search_results(query, page=page, limit=af3_limit, silent=True,
                                            before_fetch=wait_before_fetch)

            if not current() or not data: return self.addDirectory([])

            class DummyVideo: pass

            final_items = []
            # Previously only the first af3_limit rows were shown, then page+1
            # skipped the rest. Invidious can return 20 rows regardless of limit.
            # for v in data:
            #     if len(final_items) >= af3_limit: break
            #     if not v.get("videoId"): continue
            videos = [v for v in data if v.get("videoId")]
            displayed = videos[offset:offset + af3_limit]
            artworks = self._video_artworks(displayed, cancelled=lambda: not current())
            if not current(): return self.addDirectory([])
            for v, artwork in zip(displayed, artworks):
                vid = DummyVideo()
                vid.videoId = v.get("videoId")
                vid.title = v["title"] if "title" in v else localizedString(32015)
                vid.author = v.get("author", "")
                vid.channelId = v.get("authorId", "")
                vid.description = v.get("description", "")
                vid.lengthSeconds = v.get("lengthSeconds")
                vid.published = v.get("published")
                vid.videoArtwork = artwork
                final_items.append(VideoWrapper(vid, self.url))

            # Old fixed threshold hid navigation for small server responses:
            # if len(data) >= 15:
            #     next_url = f"{self.url}?action=af3_search&q={quote_plus(query)}&page={page+1}"
            # Consume cached rows before advancing the server page. No lookahead
            # request: a full final page can therefore lead to an empty page.
            next_offset = offset + af3_limit
            if next_offset < len(videos) or len(data) >= af3_limit:
                next_query = {"action": "af3_search", "q": query,
                              "page": page if next_offset < len(videos) else page + 1}
                if next_offset < len(videos):
                    next_query["offset"] = next_offset
                next_url = f"{self.url}?{urlencode(next_query)}"
                next_li = xbmcgui.ListItem(localizedString(30002))
                next_li.setProperty("tubeer.navigation", "true")
                next_li.setArt(get_dynamic_art("SEARCH"))
                final_items.append(TupleWrapper((next_url, next_li, True)))

            if not current(): return self.addDirectory([])
            return self.addDirectory(final_items)
        except: return self.addDirectory([])

    @action(cacheToDisc=False)
    def tubehaus_music(self, **kwargs):
        from invidious.music_ui import MusicUI
        return MusicUI(self).browse(**kwargs)

    @track_widget('music', skip_preview=True)
    @action(category=50000, content='videos', cacheToDisc=False)
    def music_recommendations(self, limit=None, source='topic', preview=False, page=1, widget_more=False, **kwargs):
        from invidious.music_ui import MusicUI
        return MusicUI(self).widget(limit, source=source, preview=str(preview).lower() == 'true',
                                    page=page, more=str(widget_more).lower() == 'true',
                                    refresh=str(kwargs.get('refresh', '')).lower() == 'true')

    @action(directory=False)
    def refresh_music_recommendations(self, target='widget', videoId='', source='topic', **kwargs):
        from invidious.music_ui import MusicUI
        return MusicUI(self).refresh_widget(target, videoId, source)

    @track_widget('resume')
    @action(category=50031, content='videos', cacheToDisc=False)
    def resume_widget(self, limit=12, **kwargs):
        backend = read_backend()
        if backend.kind != 'tubehaus':
            return self.addDirectory([], widgets=True)
        try:
            limit = max(1, min(36, int(limit)))
        except (TypeError, ValueError):
            limit = 12
        videos = self.__client__.resumeVideos(limit, expected_profile=backend.request_token) or []
        current = lambda: read_backend() == backend
        if not current():
            return False
        artworks = self._video_artworks(videos, cancelled=lambda: not current()) if videos else []
        items = []
        for video, artwork in zip(videos, artworks):
            item = self._create_listitem_for_video(video, artwork)
            items.append((item.getPath(), item, False))
        return current() and self.addDirectory(items, widgets=True)

    @track_widget('recommendations', require_widgets=True)
    @action(category=49995, content='videos', cacheToDisc=False)
    def home_recommendations(self, widgets='', limit=None, **kwargs):
        backend = read_backend()
        if backend.kind != 'tubehaus':
            return self.addDirectory([])
        widgets = str(widgets).lower() == 'true'
        try:
            limit = min(40, max(1, int(limit))) if limit is not None else (12 if widgets else 24)
        except (TypeError, ValueError):
            limit = 12
        current = lambda: read_backend() == backend
        videos = self.__client__.homeRecommendations(limit, expected_profile=backend.request_token) or []
        if not current():
            return False
        for video in videos:
            video['videoThumbnails'] = [{'quality': 'medium',
                'url': backend.url + '/vi/' + video['videoId'] + '/mqdefault.jpg'}]
        artworks = self._video_artworks(videos, cancelled=lambda: not current()) if videos else []
        items = [self._create_listitem_for_video(video, artwork)
                 for video, artwork in zip(videos, artworks)]
        return current() and self.addDirectory([(item.getPath(), item, False) for item in items], widgets=widgets)

    @action(directory=False)
    def tubehaus_radio(self, **kwargs):
        from invidious.music_ui import MusicUI
        return MusicUI(self).play(**kwargs)

    @action(directory=False)
    def switch_backend(self, **kwargs):
        from invidious.server_ui import switch_backend
        return switch_backend()

    @action(directory=False)
    def server_manage(self, op='menu', **kwargs):
        from invidious.server_ui import ServerUI
        return ServerUI().manage(op, **kwargs)

    @action(directory=False)
    def cast_play(self, videoId=None, playlistId=None, tubehaus_request=None, **kwargs):
        backend = read_backend()
        if backend.kind != 'tubehaus' or not videoId:
            return False
        from invidious.server_ui import cast_queue
        cancelled = lambda: read_backend() != backend
        try:
            videos = cast_queue(self.__client__.rawPlaylist, playlistId, videoId, cancelled=cancelled)
            prepared = []
            for offset in range(0, len(videos), 200):
                if cancelled():
                    return False
                for video in videos[offset:offset + 200]:
                    url = self.url + '?' + urlencode({'action': 'play', 'videoId': video['videoId'],
                                                      'tubehaus_request': tubehaus_request or ''})
                    item = xbmcgui.ListItem(video.get('title') or video['videoId'], path=url, offscreen=True)
                    item.setProperty('IsPlayable', 'true')
                    prepared.append((url, item))
            if not prepared or cancelled():
                return False
            queue = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
            if cancelled():
                return False
            queue.clear()
            queue.unshuffle()
            for url, item in prepared:
                queue.add(url, item)
            xbmc.Player().play(queue)
            return True
        except Cancelled:
            return False
        except Exception as error:
            self.logger.error(f'CAST PLAYLIST LOAD FAILED: {type(error).__name__}')
            show_notification(localizedString(46166), is_error=True)
            return False

    @track_widget('library', require_widgets=True)
    @action(category=46100, cacheToDisc=False)
    def local_playlists(self, **kwargs):
        return LibraryUI(self).browse(widgets=str(kwargs.get('widgets', '')).lower() == 'true')

    @track_widget('library', require_widgets=True)
    @action(category=46100, cacheToDisc=False)
    def local_playlist(self, playlistId=None, **kwargs):
        if not playlistId:
            return self.addDirectory([])
        return LibraryUI(self).browse(playlistId, page=kwargs.get('page', 1),
            widgets=str(kwargs.get('widgets', '')).lower() == 'true', limit=kwargs.get('limit'))

    @action(directory=False)
    def library_manage(self, op='menu', playlistId='', **kwargs):
        return LibraryUI(self).manage(op, playlistId, title=kwargs.get('title', ''))

    @action(category=31100)
    def playlists(self, **kwargs):
        if ("continuation" in kwargs): self.__updateListing__ = True
        try:
            if (items := self.__client__.tab("playlists", **kwargs)) is not None:
                return self.addDirectory(items, **kwargs)
        except: pass
        return False

    @action(category=31200)
    def streams(self, **kwargs):
        if ("continuation" in kwargs): self.__updateListing__ = True
        if ((items := self.__client__.tab("streams", **kwargs)) is not None): return self.addDirectory(items, **kwargs)
        return False

    @action(category=31300)
    def shorts(self, **kwargs):
        if ("continuation" in kwargs): self.__updateListing__ = True
        if ((items := self.__client__.tab("shorts", **kwargs)) is not None): return self.addDirectory(items, **kwargs)
        return False

    @action(directory=False)
    def select_playlist_dialog(self, target=None, **kwargs):
        if not target:
            return False
        if is_tubehaus() and target == 'liked_playlist_id':
            show_notification(localizedString(49957))
            return True
        if is_tubehaus() and target == 'play_playlist_id':
            target = 'tubehaus.play_playlist_id'
        try:
            playlists = self.__client__.user_playlists()
            if playlists is None:
                xbmcgui.Dialog().ok(localizedString(32016), localizedString(30507))
                return False
            playlist_items = (
                playlists[0]
                if isinstance(playlists, tuple)
                else (playlists.items if hasattr(playlists, "items") else playlists)
            )
            if not playlist_items:
                xbmcgui.Dialog().ok(localizedString(32016), localizedString(30507))
                return False

            names = [p.title if hasattr(p, "title") else p.get("title", "Unknown") for p in playlist_items]
            ids = [getattr(p, "playlistId", "") if hasattr(p, "playlistId") else p.get("playlistId", "") for p in playlist_items]

            if len(names) == 1:
                try: setSetting(target, ids[0])
                except: pass
                return True

            selected = xbmcgui.Dialog().select(localizedString(32018), names)

            if selected > -1 and ids[selected]:
                try: setSetting(target, ids[selected])
                except: pass
                return True
        except: pass
        return False


def dispatch(url, handle, query, *args):
    app = IVPlugin(url, int(handle))
    app._directory_url = url.partition('?')[0] + ('?' + query.lstrip('?') if query.lstrip('?') else '')
    try:
        app.dispatch(**parseQuery(query))
    finally:
        app._destroy()
        del app
        gc.collect()



if __name__ == "__main__":
    dispatch(*argv)
