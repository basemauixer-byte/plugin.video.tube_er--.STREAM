"""Kodi dialogs for active-server library and the native Send to TV protocol."""
import json
import os
import re
from datetime import datetime, timezone
from .data_paths import DOWNLOAD_PATH
from urllib.parse import quote, urlencode
from uuid import uuid4

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
from iapc import Client
from nuttig import Logger, localizedString

from .backend import DEFAULT_BACKEND, get_setting, read_backend
from .local_library import Cancelled, fetch_snapshot
from .session import IVSession
from .utils import show_notification


def switch_backend():
    kinds = ('invidious', 'tubehaus')
    current = get_setting('backend.type') or DEFAULT_BACKEND
    selected = xbmcgui.Dialog().select(localizedString(49930), [localizedString(49932), localizedString(49933)],
                                      preselect=1 if current == 'tubehaus' else 0)
    if not 0 <= selected < len(kinds):
        return False
    target = kinds[selected]
    try:
        read_backend(lambda key: target if key == 'backend.type' else get_setting(key))
    except ValueError:
        show_notification(localizedString(49986), is_error=True)
        return False
    if target == current:
        return True
    try:
        saved = xbmcaddon.Addon('plugin.video.tube_er').setSettingString('backend.type', target)
    except (RuntimeError, TypeError):
        saved = False
    if not saved:
        show_notification(localizedString(49987), is_error=True)
        return False
    xbmc.executebuiltin('Container.Refresh')
    return True


def cast_queue(fetch, playlist_id, video_id, *, cancelled=lambda: False):
    """Prepare a complete queue before replacing Kodi's existing queue."""
    if cancelled():
        raise Cancelled()
    if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise ValueError('Invalid cast video')
    if not playlist_id:
        return [{'videoId': video_id}]
    if not isinstance(playlist_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{2,160}', playlist_id):
        raise ValueError('Invalid cast playlist')
    private = playlist_id.startswith(('HP', 'IVPL')) or playlist_id in ('likes', 'wl', 'dislikes')
    rows = fetch_snapshot(
        lambda index: fetch(playlist_id, index=index, limit=10000 if private else 100),
        cancelled=cancelled, preserve_metadata=True)['videos']
    for position, row in enumerate(rows):
        if row.get('videoId') == video_id:
            return rows[position:]
    return [{'videoId': video_id}]


class ServerUI:
    def __init__(self):
        self._backend = read_backend()
        self.client = Client().instance
        self.dialog = xbmcgui.Dialog()

    def _current(self):
        return read_backend() == self._backend

    def _call(self, method, *args, **kwargs):
        if not self._current():
            return None
        result = getattr(self.client, method)(*args, expected_profile=self._backend.request_token, **kwargs)
        return result if self._current() else None

    def manage(self, op='menu', videoId='', playlistId='', index=0, **kwargs):
        if not self._current():
            return False
        if kwargs.get('profile') and kwargs['profile'] != self._backend.namespace:
            self.dialog.ok(localizedString(49946), localizedString(50037))
            return False
        try:
            if op == 'menu':
                # TUBEHAUS :: Preserve actions while matching the requested management order.
                # options = [(49934, 'create'), (49945, 'login')]
                # if read_backend().kind == 'tubehaus':
                #     options += [(49968, 'likes'), (49969, 'dislikes'), (49936, 'wl'), (49940, 'cast'), (49941, 'remote'), (49942, 'export'), (49943, 'import')]
                if self._backend.kind == 'tubehaus':
                    options = [(49968, 'likes'), (49969, 'dislikes'), (49936, 'wl'),
                               (49934, 'create'), (49940, 'cast'), (49941, 'remote'),
                               (49942, 'export'), (49943, 'import'), (49945, 'login')]
                else:
                    options = [(49934, 'create'), (49945, 'login')]
                selected = self.dialog.select(localizedString(49935), [localizedString(k) for k, _ in options])
                if not self._current():
                    return False
                return self.manage(options[selected][1]) if selected >= 0 else False
            if op in ('likes', 'dislikes', 'wl'):
                url = 'plugin://plugin.video.tube_er/?' + urlencode({'action': 'playlist', 'playlistId': op})
                xbmc.executebuiltin('Container.Update(' + url + ')')
                return True
            if op == 'download_audio':
                return self.download_audio(videoId, playlistId, kwargs.get('title', ''))
            if op == 'lyrics':
                if self._backend.kind != 'tubehaus' or not videoId or not kwargs.get('title'):
                    return False
                data = self._call('serverMusic', 'lyrics', {'v': videoId, 'title': kwargs['title'],
                    'artist': kwargs.get('artist', ''), 'len': kwargs.get('length', 0)})
                if data is None or not self._current():
                    return False
                if not isinstance(data, dict) or data.get('error') or not isinstance(data.get('lines'), list):
                    raise ValueError('Invalid lyrics response')
                lines = [line[1] for line in data['lines']
                         if isinstance(line, (list, tuple)) and len(line) == 2 and isinstance(line[1], str)]
                text = '\n'.join(lines).strip() or localizedString(48251)
                self.dialog.textviewer(kwargs['title'], text, usemono=False)
                return True
            if op in ('remove_history', 'remove_resume'):
                if op == 'remove_resume' and not self.dialog.yesno(localizedString(50036), localizedString(50038)):
                    return False
                result = self._call('removeHistory' if op == 'remove_history' else 'removeResume', videoId)
                if not self._current():
                    return False
                if result:
                    xbmc.executebuiltin('Container.Refresh')
                return bool(result)
            if op == 'create':
                result = self._call('createPlaylist')
                return result if self._current() else False
            if op == 'login':
                result = self._call('fetchSid')
                if not self._current():
                    return False
                show_notification(localizedString(49945), is_error=not result)
                return bool(result)
            if op in ('watch_later', 'dislike'):
                result = self._call('setVideoList', videoId, 'wl' if op == 'watch_later' else 'dislikes', True)
                return result if self._current() else False
            if op == 'move':
                if not videoId or kwargs.get('profile') != self._backend.namespace:
                    self.dialog.ok(localizedString(49938), localizedString(50034))
                    return False
                value = self.dialog.input(localizedString(49938), defaultt=str(int(index) + 1), type=xbmcgui.INPUT_NUMERIC)
                if not value or not self._current():
                    return False
                result = self._call('movePlaylistVideo', playlistId, int(index), int(value) - 1, videoId)
                if result is False and self._current():
                    self.dialog.ok(localizedString(49938), localizedString(50034))
                return bool(result) and self._current()
            if op == 'cast':
                return self.cast(videoId, playlistId)
            if op == 'remote':
                device = self.device()
                return self.remote(device) if device else False
            if op == 'export':
                return self.export()
            if op == 'import':
                return self.import_library()
            return False
        except Exception as error:
            xbmc.log('[TUBE.ER server] ' + type(error).__name__, xbmc.LOGWARNING)
            if self._current():
                show_notification(localizedString(49946), is_error=True)
            return False

    def _download_target(self):
        labels = [localizedString(51014), localizedString(51015), localizedString(51016)]
        selected = self.dialog.select(localizedString(51013), labels, preselect=0)
        return ('server', 'device', 'both')[selected] if 0 <= selected < len(labels) else None

    def _download_bitrate(self):
        rates = [None, 48000, 64000, 96000, 128000, 132000, 160000, 192000, 256000, 320000, 512000]
        labels = [localizedString(51019)] + [f'{rate // 1000} kbps' for rate in rates[1:]]
        selected = self.dialog.select(localizedString(51018), labels, preselect=0)
        return rates[selected] if 0 <= selected < len(rates) else False

    def _download_format(self, formats):
        available = [value for value in ('m4a', 'webm') if value in formats]
        if not available:
            return None
        labels = [localizedString(51027) if value == 'm4a' else localizedString(51028) for value in available]
        selected = self.dialog.select(localizedString(51017), labels, preselect=0)
        return available[selected] if 0 <= selected < len(available) else None

    @staticmethod
    def _audio_formats(data, extension=None):
        rows = []
        for item in (data.get('adaptiveFormats') or ()) if isinstance(data, dict) else ():
            mime = str(item.get('type') or item.get('mimeType') or '').split(';', 1)[0].lower()
            ext = {'audio/mp4': 'm4a', 'audio/webm': 'webm'}.get(mime)
            if ext and (extension is None or ext == extension) and str(item.get('itag', '')).isdigit():
                rows.append(item)
        return rows

    @staticmethod
    def _height(item):
        label = str(item.get('qualityLabel') or item.get('resolution') or '')
        match = re.search(r'(?:x|^)(\d{3,4})p?$', label) or re.search(r'(\d{3,4})p', label)
        return int(match.group(1)) if match else 0

    def _video_choices(self, data):
        rows = data.get('adaptiveFormats') or [] if isinstance(data, dict) else []
        audio_by_ext = {}
        videos = []
        for item in rows:
            mime = str(item.get('type') or item.get('mimeType') or '').split(';', 1)[0].lower()
            itag = str(item.get('itag') or '')
            if not itag.isdigit():
                continue
            if mime in ('audio/mp4', 'audio/webm'):
                ext = 'm4a' if mime == 'audio/mp4' else 'webm'
                audio_by_ext.setdefault(ext, []).append(item)
            elif mime in ('video/mp4', 'video/webm') and self._height(item):
                videos.append((item, 'mp4' if mime == 'video/mp4' else 'webm'))
        choices = []
        for video, ext in videos:
            audio_ext = 'm4a' if ext == 'mp4' else 'webm'
            tracks = audio_by_ext.get(audio_ext) or []
            if not tracks:
                continue
            audio = max(tracks, key=lambda row: (bool((row.get('audioTrack') or {}).get('audioIsDefault', True)),
                                                   int(row.get('bitrate') or 0)))
            height = self._height(video)
            label = f'{height}p {ext.upper()}'
            choices.append((label, {
                'v': str(video['itag']), 'a': str(audio['itag']), 'ext': ext, 'at': str((audio.get('audioTrack') or {}).get('id') or ''),
                'height': height}))
        choices.sort(key=lambda row: (row[1]['ext'] != 'mp4', abs(row[1]['height'] - 1080), -row[1]['height']))
        return choices

    @staticmethod
    def _download_notice(message, *, is_error=False):
        heading = f'[B][COLOR orange]| TUBE.ER : {localizedString(51024)} |[/COLOR][/B]'
        show_notification(message, title=heading, is_error=is_error)

    def _wait_download(self, transport, kind, job, title, monitor):
        last_step = 0
        for _ in range(36000):
            if monitor.abortRequested() or not self._current():
                return None
            status = transport.download_status(kind, job)
            if not self._current():
                return None
            if not isinstance(status, dict):
                raise ValueError('Invalid download status')
            state = str(status.get('status') or '')
            if state in ('done', 'complete'):
                return status
            if state in ('error', 'failed'):
                raise ValueError('Download failed')
            total = max(1, int(status.get('total') or 100))
            done = int(status.get('done') or 0)
            pct = int(status.get('pct') or (100 * done // total))
            step = min(90, (pct // 10) * 10)
            if step > last_step:
                last_step = step
                label = str(status.get('current') or title)[:180]
                self._download_notice(f'[B][COLOR limegreen]{step} %[/COLOR][/B]  {label}')
            if monitor.waitForAbort(1):
                return None
        raise TimeoutError('Download job did not finish in time')

    def _download_to_device(self, transport, kind, job, title, extension):
        configured = get_setting('tubehaus.download.path')
        folder = configured or DOWNLOAD_PATH
        folder = xbmcvfs.translatePath(folder)
        os.makedirs(folder, exist_ok=True)
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', ' ', str(title)).strip(' .')[:100] or 'ZMRD-HAUS'
        suffix = 'zip' if kind == 'playlist' else extension
        destination = os.path.join(folder, stem + '.' + suffix)
        if not transport.download_to_path(kind, job, destination):
            raise ValueError('Could not save the downloaded file')
        return destination

    def finish_download(self, profile, kind, job, title, extension, target):
        if (self._backend.kind != 'tubehaus' or self._backend.request_token != profile
                or kind not in ('video', 'playlist') or not re.fullmatch(r'[a-f0-9]{16,32}', job)
                or target not in ('server', 'device', 'both') or extension not in ('m4a', 'webm', 'mp4')):
            return False
        monitor = xbmc.Monitor()

        def active():
            return not monitor.abortRequested() and self._current()

        if not active():
            return False
        # A separate session keeps network waits outside the playback service's backend lock.
        session = IVSession(Logger(component='download'))
        try:
            session.__setup__(self._backend)
            transport = session.native
            transport.configure_cache(None, is_current=active)
            if self._wait_download(transport, kind, job, title, monitor) is None or not active():
                return False
            saved = (title[:180] if target == 'server'
                     else self._download_to_device(transport, kind, job, title, extension))
            if not active():
                return False
            self._download_notice(f'[B][COLOR limegreen]100 %[/COLOR][/B]  {localizedString(51020)}: {saved}')
            return True
        except Exception as error:
            xbmc.log('[TUBE.ER download] ' + type(error).__name__, xbmc.LOGWARNING)
            if active():
                self._download_notice(localizedString(49946), is_error=True)
            return False
        finally:
            session.__stop__()

    def download_audio(self, video_id, playlist_id, title=''):
        if self._backend.kind != 'tubehaus':
            return False
        if playlist_id:
            if not re.fullmatch(r'[A-Za-z0-9_-]{2,160}', playlist_id) or playlist_id.startswith('IVPL'):
                return False
        elif not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            return False
        if not self._current():
            return False
        target = self._download_target()
        if not target or not self._current():
            return False
        ids = [video_id]
        title = title or video_id
        if playlist_id:
            private = playlist_id.startswith('HP') or playlist_id in ('likes', 'wl', 'dislikes')
            snapshot = fetch_snapshot(
                lambda index: self._call('rawPlaylist', playlist_id, index=index,
                                         limit=10000 if private else 100, fallback=not private),
                cancelled=lambda: not self._current())
            ids = [row['videoId'] for row in snapshot['videos']]
            title = snapshot['title'] or playlist_id
        if not ids or len(ids) > 10000:
            show_notification(localizedString(49985))
            return False
        if playlist_id:
            capabilities = self._call('downloadCapabilities') or {}
            formats = capabilities.get('playlist_formats', ['m4a']) if isinstance(capabilities, dict) else ['m4a']
            extension = self._download_format(formats)
            bitrate = self._download_bitrate()
            if not extension or bitrate is False or not self._current():
                return False
            job = self._call('archiveAudio', title, ids, extension, bitrate, target)
            kind = 'playlist'
        else:
            mode = self.dialog.select(localizedString(51011),
                                      [localizedString(51012), localizedString(51029)], preselect=0)
            if mode not in (0, 1) or not self._current():
                return False
            formats = self._call('videoDownloadFormats', video_id)
            if not isinstance(formats, dict):
                raise ValueError('Video formats are unavailable')
            if mode == 0:
                audio_rows = self._audio_formats(formats)
                extensions = sorted({'m4a' if str(row.get('type') or row.get('mimeType') or '').startswith('audio/mp4') else 'webm'
                                     for row in audio_rows})
                extension = self._download_format(extensions)
                bitrate = self._download_bitrate()
                if not extension or bitrate is False:
                    return False
                candidates = self._audio_formats(formats, extension)
                chosen = max(candidates, key=lambda row: (bool((row.get('audioTrack') or {}).get('audioIsDefault', True)),
                                                           int(row.get('bitrate') or 0)))
                if bitrate is not None:
                    chosen = min(candidates, key=lambda row: abs(int(row.get('bitrate') or 0) - bitrate))
                payload = {'id': video_id, 'v': '', 'a': str(chosen['itag']), 'ext': extension,
                           'name': title, 'target': target, 'at': str((chosen.get('audioTrack') or {}).get('id') or '')}
            else:
                choices = self._video_choices(formats)
                selected = self.dialog.select(localizedString(51030), [row[0] for row in choices], preselect=0)
                if not 0 <= selected < len(choices):
                    return False
                payload = dict(choices[selected][1], id=video_id, name=title, target=target)
            if not self._current():
                return False
            job = self._call('startVideoDownload', payload)
            kind = 'video'
            extension = payload['ext']
        if not job or not self._current():
            return False
        if target == 'server':
            self._download_notice(localizedString(50005))
        args = (self._backend.request_token, kind, job, title, extension, target)
        encoded = ','.join(quote(str(arg), safe='') for arg in args)
        xbmc.executebuiltin(f'RunScript(plugin.video.tube_er,finishServerDownload,{encoded})')
        return True

    def device(self):
        if not self._current():
            return None
        result = self._call('serverCastDevices')
        if not self._current() or result is None:
            return None
        if not isinstance(result, dict) or result.get('error') or not isinstance(result.get('devices'), list):
            raise ValueError('Invalid devices response')
        own = xbmcaddon.Addon('plugin.video.tube_er').getSettings().getString('tubehaus.device_id')
        devices = []
        for device in result['devices']:
            if not isinstance(device, dict) or not isinstance(device.get('id'), str) or not device['id']:
                raise ValueError('Invalid device ID')
            if device['id'] == own:
                continue
            name = device.get('name')
            if name is None or name == '':
                name = device['id']
            if not isinstance(name, str):
                raise ValueError('Invalid device name')
            devices.append(dict(device, name=name))
        devices.sort(key=lambda d: not d.get('tv'))
        if not self._current():
            return None
        if not devices:
            self.dialog.ok(localizedString(49940), localizedString(49947))
            return None
        selected = self.dialog.select(localizedString(49940), [d['name'] for d in devices])
        return devices[selected] if selected >= 0 and self._current() else None

    def send(self, device, cmd):
        if not self._current():
            return False
        settings = xbmcaddon.Addon('plugin.video.tube_er').getSettings()
        from tubehaus_bridge import format_device_name
        name = format_device_name(settings.getString('tubehaus.name'))
        if not self._current():
            return False
        result = self._call('serverCastSend', {'to': device['id'], 'from': name, 'cmd': cmd})
        return result if self._current() else False

    def cast(self, video_id='', playlist_id=''):
        if not self._current():
            return False
        offset = 0
        source_file = ''
        player = xbmc.Player()
        if player.isPlayingVideo():
            current_id = player.getVideoInfoTag().getUniqueID('tubeer.video')
            if not video_id:
                video_id = current_id
            if current_id == video_id:
                offset = max(0, int(player.getTime()))
                if offset:
                    try:
                        source_file = player.getPlayingFile()
                    except Exception:
                        pass  # A vanished local source must not prevent sending the video.
        if not video_id:
            video_id = self.dialog.input(localizedString(49948))
        if not video_id or not self._current():
            return False
        device = self.device()
        if not device or not self._current():
            return False
        command = {'type': 'play', 'id': video_id, 't': offset}
        if playlist_id:
            command['list'] = playlist_id
        if self.send(device, command) and self._current():
            if offset and source_file:
                try:
                    same_source = (player.isPlayingVideo() and player.getPlayingFile() == source_file
                                   and player.getVideoInfoTag().getUniqueID('tubeer.video') == video_id)
                    if same_source and self._current():
                        # pause() toggles and would resume an already paused source.
                        reply = json.loads(xbmc.executeJSONRPC(json.dumps({
                            'jsonrpc': '2.0', 'id': 1, 'method': 'Player.PlayPause',
                            'params': {'playerid': 1, 'play': False}})))
                        if not isinstance(reply, dict) or 'error' in reply:
                            raise ValueError('Local pause failed')
                except Exception as error:
                    # The receiver already accepted playback; keep its controls usable.
                    if self._current():
                        xbmc.log('[TUBE.ER server] local pause unavailable: ' + type(error).__name__, xbmc.LOGWARNING)
            return self.remote(device)
        return False

    def remote(self, device):
        options = [(49949, {'type': 'toggle'}), (49950, {'type': 'seek', 'd': -10}),
                   (49951, {'type': 'seek', 'd': 10}), (49952, {'type': 'seek', 'd': -60}),
                   (49953, {'type': 'seek', 'd': 60}), (49954, None), (49955, {'type': 'stop'})]
        while True:
            if not self._current():
                return False
            selected = self.dialog.select(device['name'], [localizedString(k) for k, _ in options])
            if not self._current():
                return False
            if selected < 0:
                return True
            command = options[selected][1]
            if command is None:
                value = self.dialog.input(localizedString(49954), defaultt='30')
                if not self._current():
                    return False
                if not value:
                    continue
                command = {'type': 'seek', 'd': max(-3600, min(3600, int(value)))}
            if not self.send(device, command):
                return False

    def export(self):
        if not self._current():
            return False
        folder = self.dialog.browseSingle(0, localizedString(49942), 'files')
        if not folder or not self._current():
            return False
        data = self._call('serverExport')
        if not self._current() or not isinstance(data, dict) or data.get('format') != 'tubehaus-backup':
            return False
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        # TUBEHAUS :: Portable filename for the unified visible brand; backup format unchanged.
        # path = folder.rstrip('/\\') + '/TUBEHAUS-' + stamp + '.json'
        path = folder.rstrip('/\\') + '/ZMRD-HAUS-' + stamp + '-' + uuid4().hex.upper() + '.JSON'
        temporary = path + '.TMP'
        if not self._current():
            return False
        try:
            with xbmcvfs.File(temporary, 'w') as target:
                if not self._current():
                    return False
                if not target.write(payload):
                    raise OSError('Backup write failed')
            if not self._current():
                return False
            if not xbmcvfs.rename(temporary, path):
                raise OSError('Backup rename failed')
        finally:
            if xbmcvfs.exists(temporary):
                xbmcvfs.delete(temporary)
        if not self._current():
            return False
        self.dialog.ok(localizedString(49942), path)
        return True

    def import_library(self):
        if not self._current():
            return False
        path = self.dialog.browseSingle(1, localizedString(49943), 'files', '.json|.csv|.opml|.xml|.html|.txt')
        if not path or not self._current():
            return False
        with xbmcvfs.File(path) as source:
            raw = bytes(source.readBytes(40_000_001))
        if not self._current():
            return False
        if len(raw) > 40_000_000:
            raise ValueError('Import exceeds ZMRD|HAUS limit')
        body = {'text': raw.decode('utf-8-sig'), 'name': path.rsplit('/', 1)[-1], 'dry': True}
        is_text = path.lower().endswith('.txt')
        if is_text:
            # Reserved filenames such as Likes.txt would otherwise change account lists.
            body['name'] = 'TubeER.txt'
        preview = self._call('serverImport', body)
        if not self._current() or not isinstance(preview, dict) or not preview.get('format'):
            return False
        text = '\n'.join(str(k) + ': ' + str(len(preview.get(k) or [])) for k in ('subs', 'hist', 'playlists', 'wl', 'likes'))
        if is_text:
            lists = preview.get('playlists')
            if preview.get('format') != 'video-list' or not isinstance(lists, list) or not lists:
                self.dialog.ok(localizedString(49943), localizedString(56296))
                return False
            videos = lists[0].get('items')
            if not videos:
                return False
            name = self.dialog.input(localizedString(56295), defaultt=os.path.basename(path)[:-4]).strip()[:150]
            if not name or not self._current():
                return False
            # Reuse the server's normalized IDs in their original order.
            payload = {'format': 'tubehaus-backup', 'playlists': {'new': {'title': name, 'items': videos}}}
            body = {'text': json.dumps(payload, ensure_ascii=False), 'name': 'playlist.json', 'dry': True}
            text = f"{name} · {len(videos)}\n" + localizedString(56297)
        if not self.dialog.yesno(localizedString(49943), text) or not self._current():
            return False
        body['dry'] = False
        result = self._call('serverImport', body)
        if is_text and self._current():
            success = isinstance(result, dict) and result.get('format') == 'tubehaus' and not result.get('dry')
            self.dialog.ok(localizedString(49943), localizedString(56298 if success else 56299))
            return success
        return bool(result) if self._current() else False
