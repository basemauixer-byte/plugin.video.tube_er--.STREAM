"""Kodi views for the offline library. HTTP is restricted to explicit refresh."""
from nuttig.sf_context_style import items as _sf_cm_items, labels as _sf_cm_labels, label as _sf_cm_label
from datetime import datetime, timezone
import json
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import requests
import xbmc
import xbmcgui
import xbmcvfs
from nuttig import localizedString
from invidious.local_library import Library, Cancelled, SnapshotError, playlist_id, snapshot_id, fetch_snapshot, MAX_IMPORT_BYTES
from invidious.presentation import get_art, apply_channel_metadata, art_options, set_video_art
from .backend import claim_legacy_profile, read_backend
from .local_library import migrate_legacy_library
from .artwork import image_quality, select_video_artwork, resolve_video_artworks
from . import render_context
from .tubehaus_api import TubeHausAPI
from .data_paths import data_path, migrate_once


class LibraryUI:
    def __init__(self, plugin, library=None):
        self.plugin = plugin
        backend = read_backend()
        self._profile = backend.namespace
        if library is None:
            legacy = data_path('PLAYLISTS', 'library.sqlite')
            scoped = legacy.parent / backend.namespace / 'library.sqlite'
            target = data_path('PLAYLISTS', backend.namespace.upper(), 'LIBRARY.SQLITE')
            migrate_once(scoped, target, migrate_legacy_library)
            if backend.kind == 'invidious' and legacy.exists() and not target.exists():
                if claim_legacy_profile(legacy.with_suffix('.legacy-profile'), backend.namespace):
                    migrate_once(legacy, target, migrate_legacy_library)
            library = Library(target)
        self.library = library

    def _url(self, action, **kwargs):
        return self.plugin.url + '?' + urlencode({'action': action, **kwargs})

    def _command(self, op, identifier=''):
        return 'RunPlugin(' + self._url('library_manage', op=op, playlistId=identifier) + ')'

    def _button(self, label, op):
        item = xbmcgui.ListItem(localizedString(label))
        item.setArt(get_art('SETTINGS'))
        item.setProperty('IsPlayable', 'false')
        return (self._url('library_manage', op=op), item, False)

    @render_context.directory_items()
    def browse(self, identifier=None, page=1, widgets=False, limit=None):
        backend = read_backend()
        if backend.namespace != self._profile:
            return self.plugin.addDirectory([], widgets=widgets)
        def current():
            try:
                return read_backend() == backend
            except Exception:
                return False
        rows = []
        if identifier is None:
            entries = self.library.list()
            if not current():
                return self.plugin.addDirectory([], widgets=widgets)
            if not widgets:
                rows.append(self._button(46101, 'menu'))
            for entry in entries:
                item = xbmcgui.ListItem(entry['name'])
                item.setArt(get_art('PLAYLIST'))
                template = render_context.value(('library.playlist_count', self), lambda: localizedString(46117))
                item.getVideoInfoTag().setPlot(template.format(entry['count']))
                actions = render_context.value(('library.playlist_menu', self), lambda: _sf_cm_items([(localizedString(label), op)
                    for label, op in ((46129, 'play_all'), (46130, 'play_random'), (46104, 'refresh'), (46105, 'rename'), (46106, 'up'),
                                      (46107, 'down'), (46108, 'widget'), (46109, 'remove'))]))
                item.addContextMenuItems([(label, self._command(op, entry['id'])) for label, op in actions])
                rows.append((self._url('local_playlist', playlistId=entry['id'], **({'widgets': 'true'} if widgets else {})), item, True))
        else:
            try:
                page = max(1, int(page))
                size = (self.plugin._safe_get_int('library.widget.limit', 20) if limit is None else int(limit)) if widgets else 50
                size = max(1, min(200, size))
                start = (page - 1) * size
                entry = self.library.get(playlist_id(identifier), offset=start, limit=size)
            except (KeyError, ValueError, TypeError):
                return self.plugin.addDirectory([], widgets=widgets)
            if not current():
                return self.plugin.addDirectory([], widgets=widgets)
            artworks = self._video_artworks(entry['videos'], widgets=widgets)
            if not current():
                return self.plugin.addDirectory([], widgets=widgets)
            for video, artwork in zip(entry['videos'], artworks):
                rows.append(self._video_menu(self._video_item(video, artwork), identifier))
            if not widgets and start + size < entry['count']:
                item = xbmcgui.ListItem(localizedString(30002))
                item.setProperty('tubeer.navigation', 'true')
                item.setArt(get_art('NEXT'))
                rows.append((self._url('local_playlist', playlistId=identifier, page=page+1), item, True))
        if not current():
            return self.plugin.addDirectory([], widgets=widgets)
        return self.plugin.addDirectory(rows, widgets=widgets)

    def _video_menu(self, row, identifier):
        menu = render_context.value(('library.video_menu', self, identifier), lambda: _sf_cm_items([
            (localizedString(label), self._command(op, identifier))
            for label, op in ((46129, 'play_all'), (46130, 'play_random'),
                              (46104, 'refresh'), (46108, 'widget'))]))
        # Each Kodi item owns a list; translated commands live only for this render.
        row[1].addContextMenuItems(list(menu))
        return row

    def _video_artworks(self, videos, widgets=False):
        if widgets and not self.plugin._safe_get_bool('library.widget.thumbnails', True):
            return [{} for _ in videos]
        selected = read_backend()
        if selected.namespace != self._profile:
            return []
        quality = image_quality(widgets=widgets)
        background = (art_options()[2] == 'video'
                      and self.plugin._safe_get_bool('library.widget.background', True))
        artworks = [select_video_artwork(v['videoThumbnails'], quality, background=background)
                    for v in videos]
        if background:
            # Old snapshots may only retain one URL. Reuse saved art without probes.
            for art in artworks:
                if fanart := art.get('fanart') or art.get('landscape') or art.get('thumb'):
                    art['fanart'] = fanart
        if selected.kind != 'tubehaus':
            return [{key: f'https:{url}' if url.startswith('//') else url
                     for key, url in art.items()} for art in artworks]
        from iapc import Client
        try:
            client = Client()
            return resolve_video_artworks(artworks, lambda urls: client.instance.resourceUrls(
                urls, expected_profile=selected.request_token), cancelled=lambda: read_backend() != selected)
        except Exception as error:
            xbmc.log('[TUBE.ER library] artwork unavailable: ' + type(error).__name__, xbmc.LOGWARNING)
            return [{} for _ in videos]

    def _video_item(self, video, artwork):
        from .items import Video

        url = self._url('play', videoId=video['videoId'])
        item = xbmcgui.ListItem(video['title'], offscreen=True)
        item.setPath(url)
        info = item.getVideoInfoTag()
        info.setTitle(video['title'])
        info.setMediaType('video')
        info.setDuration(video['lengthSeconds'])
        if video['author']:
            apply_channel_metadata(info, video['author'])
        set_video_art(item, artwork)
        item.setProperty('IsPlayable', 'true')
        item.addContextMenuItems(_sf_cm_items(
            Video.video_menus(video['videoId'], video.get('authorId'), video.get('author'),
                              title=video['title'])))
        return (url, item, False)

    @render_context.directory_items()
    def _play(self, identifier, shuffle=False):
        backend = read_backend()
        if backend.namespace != self._profile:
            return False
        def current():
            try:
                return read_backend() == backend
            except Exception:
                return False
        try:
            videos = self.library.get(playlist_id(identifier))['videos']
        except Exception:
            if not current():
                return False
            raise
        if not current():
            return False
        if not videos:
            xbmcgui.Dialog().ok(localizedString(46100), localizedString(46131))
            return False
        # Prepare before clearing the current queue; no extraction/HTTP here.
        prepared, progress = [], None
        try:
            if len(videos) > 200:
                progress = xbmcgui.DialogProgress()
                progress.create(localizedString(46100), localizedString(46132))
            for index, video in enumerate(videos):
                if progress is not None and progress.iscanceled():
                    return False
                if index % 100 == 0:
                    if not current():
                        return False
                    artworks = self._video_artworks(videos[index:index+100])
                    if (progress is not None and progress.iscanceled()) or not current():
                        return False
                prepared.append(self._video_item(video, artworks[index % 100]))
                if progress is not None and index % 100 == 0:
                    progress.update(int(100 * index / len(videos)))
            if progress is not None and progress.iscanceled():
                return False
        except Exception:
            if not current():
                return False
            raise
        finally:
            if progress is not None: progress.close()
        if not current():
            return False
        queue = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        queue.clear()
        queue.unshuffle()
        for url, item, _ in prepared:
            queue.add(url, item)
        if shuffle:
            queue.shuffle()
        xbmc.Player().play(queue)
        return True

    def _progress(self):
        progress = xbmcgui.DialogProgress()
        progress.create(localizedString(46100), localizedString(46118))
        return progress

    def _fetch_page(self, session, identifier, index, cancelled=lambda: False, *, backend=None):
        backend = backend or read_backend()
        if backend.kind == 'tubehaus':
            if cancelled(): raise Cancelled()
            if identifier.startswith('HP') or identifier in ('wl', 'likes', 'dislikes'):
                return session.playlist(identifier, index=index, limit=100)
            from invidious.playlist_pages import playlist_window
            return playlist_window(
                lambda page: session.get('/api/v1/playlists/' + identifier, params={'page': page}),
                index, cancelled=cancelled)
        base = backend.url
        parts = urlsplit(base)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
            raise ValueError('Configure your Invidious instance first')
        api = backend.api_path
        with session.get(f'{base}/{api}/playlists/{identifier}', params={'index': index},
                         timeout=(3, 15), allow_redirects=False, stream=True) as response:
            response.raise_for_status()
            if response.status_code != 200: raise ValueError('Invalid playlist response')
            payload = bytearray()
            for chunk in response.iter_content(65536):
                if cancelled(): raise Cancelled()
                if len(payload) + len(chunk) > MAX_IMPORT_BYTES:
                    raise ValueError('Playlist response exceeds size limit')
                payload.extend(chunk)
            return json.loads(payload)

    def _youtube_snapshot(self, identifier, cancelled, progress):
        from .youtube_playlist import fetch_youtube_snapshot
        progress.update(0, localizedString(46174))
        return fetch_youtube_snapshot(identifier, cancelled=cancelled,
            progress=lambda count, total: progress.update(min(100, int(100*count/max(1, total))),
                localizedString(46119).format(count, total)))

    def refresh(self, identifier):
        progress = None
        offset = 0
        try:
            backend = read_backend()
            if backend.namespace != self._profile: raise Cancelled()
            current = self.library.get(playlist_id(identifier), limit=0)
            progress = self._progress()
            cancelled = lambda: progress.iscanceled() or read_backend() != backend
            if cancelled(): raise Cancelled()
            from contextlib import closing
            try:
                transport = (TubeHausAPI(backend.url, backend.username, backend.password, timeout=(3, 15))
                             if backend.kind == 'tubehaus' else requests.Session())
                with closing(transport) as session:
                    if backend.kind == 'invidious' and backend.auth_enabled and backend.sid:
                        session.cookies.set('SID', backend.sid)
                    def fetch(index):
                        nonlocal offset
                        offset = index
                        return self._fetch_page(session, identifier, index, cancelled, backend=backend)
                    snapshot = fetch_snapshot(
                        fetch,
                        cancelled=cancelled,
                        progress=lambda count, total: progress.update(min(100, int(100*count/max(1, total))),
                                                                      localizedString(46119).format(count, total)))
            except (SnapshotError, requests.RequestException, json.JSONDecodeError):
                if cancelled(): raise Cancelled()
                # Account playlists and mixes must never be sent to YouTube.
                if identifier.startswith(('HP', 'IVPL', 'RD')): raise
                snapshot = self._youtube_snapshot(identifier, cancelled, progress)
                if snapshot is None: raise
            if cancelled(): raise Cancelled()
            self.library.replace(identifier, snapshot, current['revision'])
            missing = snapshot.get('unavailable_count', 0)
            if type(missing) is int and missing > 0:
                progress.close()
                progress = None
                xbmcgui.Dialog().ok(localizedString(46100),
                    localizedString(46175).format(len(snapshot['videos']), missing))
            return True
        except Cancelled:
            return False
        except Exception as error:
            details = error.diagnostic() if isinstance(error, SnapshotError) else f'offset={offset}'
            status = getattr(error, 'status', None)
            if type(status) is not int:
                status = getattr(getattr(error, 'response', None), 'status_code', None)
            if type(status) is int and 100 <= status <= 599:
                details += f', HTTP={status}'
            xbmc.log('[TUBE.ER library] refresh failed: ' + type(error).__name__ + ' (' + details + ')', xbmc.LOGWARNING)
            xbmcgui.Dialog().ok(localizedString(46100), localizedString(46120))
            return False
        finally:
            if progress is not None: progress.close()

    def _check_profile(self):
        if read_backend().namespace != self._profile:
            raise Cancelled()

    def _import(self):
        self._check_profile()
        path = xbmcgui.Dialog().browseSingle(1, localizedString(46112), 'files', '.json|.txt|.m3u|.m3u8')
        if not path: return False
        self._check_profile()
        with xbmcvfs.File(path) as source:
            raw = bytes(source.readBytes(MAX_IMPORT_BYTES+1))
        if len(raw) > MAX_IMPORT_BYTES: raise ValueError('Import exceeds 50 MiB')
        text = raw.decode('utf-8-sig')
        if path.lower().endswith('.json') or text.lstrip().startswith('{'):
            document = json.loads(text)
            self._check_profile()
            count = self.library.import_data(document)
        else:
            self._check_profile()
            count = self.library.import_links(text)
        self._check_profile()
        xbmcgui.Dialog().ok(localizedString(46100), localizedString(46122).format(count))
        return True

    def _export(self):
        self._check_profile()
        folder = xbmcgui.Dialog().browseSingle(0, localizedString(46113), 'files')
        if not folder: return False
        self._check_profile()
        payload = json.dumps(self.library.export_data(), ensure_ascii=False, indent=2)
        if len(payload.encode('utf-8')) > MAX_IMPORT_BYTES: raise ValueError('Export exceeds 50 MiB')
        self._check_profile()
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        path = folder.rstrip('/\\') + '/TUBE-ER-playlists-' + stamp + '-' + uuid4().hex[:8] + '.json'
        temporary = path + '.tmp'
        try:
            with xbmcvfs.File(temporary, 'w') as target:
                if not target.write(payload): raise OSError('Export write failed')
            self._check_profile()
            if not xbmcvfs.rename(temporary, path): raise OSError('Export rename failed')
        finally:
            if xbmcvfs.exists(temporary): xbmcvfs.delete(temporary)
        self._check_profile()
        xbmcgui.Dialog().ok(localizedString(46100), localizedString(46123) + '\n' + path)
        return True

    def manage(self, op='menu', identifier='', title=''):
        dialog = xbmcgui.Dialog()
        try:
            self._check_profile()
            if op == 'save':
                identifier = snapshot_id(identifier)
                op = 'add'
            if op == 'menu':
                options = [(46102, 'add'), (46112, 'import'), (46113, 'export'), (46114, 'help')]
                selected = dialog.select(localizedString(46101), _sf_cm_labels([localizedString(label) for label, _ in options]))
                return self.manage(options[selected][1]) if selected >= 0 else False
            if op == 'help':
                dialog.textviewer(localizedString(46100), localizedString(46115))
                return True
            if op == 'add':
                source = identifier or dialog.input(localizedString(46103))
                if not source: return False
                self._check_profile()
                try: identifier = playlist_id(source)
                except ValueError:
                    dialog.ok(localizedString(46100), localizedString(46121))
                    return False
                try:
                    existing = self.library.get(identifier, limit=0)
                except KeyError:
                    pass
                else:
                    self._check_profile()
                    # A failed first fetch or imported link has no snapshot yet.
                    # Retrying the same link should finish it, preserving its name.
                    if isinstance(existing, dict) and existing.get('updated') == 0 and existing.get('count') == 0:
                        success = self.refresh(identifier)
                        self._check_profile()
                        xbmc.executebuiltin('Container.Refresh')
                        return success
                    dialog.ok(localizedString(46100), localizedString(46124))
                    return False
                name = dialog.input(localizedString(46110), defaultt=title or identifier)
                if not name: return False
                self._check_profile()
                self.library.add(identifier, name)
                success = self.refresh(identifier)
                self._check_profile()
                xbmc.executebuiltin('Container.Refresh')
                return success
            elif op in {'play_all', 'play_random'}:
                return self._play(identifier, shuffle=op == 'play_random')
            elif op == 'import':
                if not self._import(): return False
            elif op == 'export':
                return self._export()
            elif op in {'refresh', 'rename', 'up', 'down', 'remove', 'widget'}:
                entry = self.library.get(playlist_id(identifier), limit=0)
                self._check_profile()
                if op == 'refresh':
                    if not self.refresh(identifier): return False
                elif op == 'rename':
                    name = dialog.input(localizedString(46110), defaultt=entry['name'])
                    if not name: return False
                    self._check_profile()
                    self.library.rename(identifier, name)
                elif op in {'up', 'down'}:
                    self.library.move(identifier, -1 if op == 'up' else 1)
                elif op == 'remove':
                    if not dialog.yesno(localizedString(46109), localizedString(46111) + '\n' + entry['name']): return False
                    self._check_profile()
                    self.library.remove(identifier)
                else:
                    dialog.textviewer(localizedString(46108), self._url('local_playlist', playlistId=identifier, widgets='true'))
                    return True
            else:
                raise ValueError('Unknown library action')
            self._check_profile()
            xbmc.executebuiltin('Container.Refresh')
            return True
        except Cancelled:
            return False
        except Exception as error:
            xbmc.log('[TUBE.ER library] operation failed: ' + type(error).__name__, xbmc.LOGWARNING)
            dialog.ok(localizedString(46100), localizedString(46125))
            return False
