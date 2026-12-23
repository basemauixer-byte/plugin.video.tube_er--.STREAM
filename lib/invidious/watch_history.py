"""Bounded periodic position reports for this addon's TubeHaus videos only."""
import json
import re
import threading
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import xbmc
import xbmcaddon
import xbmcgui
from .backend import read_backend


class PlaybackHistory:
    def __init__(self, instance, player=None):
        self.stopped = threading.Event()
        self.playback_started = threading.Event()
        if player is None:
            wake = self.playback_started.set

            class PlaybackObserver(xbmc.Player):
                def onAVStarted(self):
                    wake()

            player = PlaybackObserver()
        self.instance, self.player = instance, player
        self.thread = None
        self.radio_attempt = None
        self._music_sample = None
        self.last_report = None
        self._last_sample = None
        self._next_report = 0
        self._pending_final = None

    def extend_radio(self):
        if not self.player.isPlayingVideo():
            return
        tag = self.player.getVideoInfoTag()
        token = tag.getUniqueID('tubeer.radio')
        video_id = tag.getUniqueID('tubeer.video')
        if not re.fullmatch(r'[a-f0-9]{32}', token or '') or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id or ''):
            return
        backend = read_backend()
        if backend.kind != 'tubehaus' or tag.getUniqueID('tubeer.profile') != backend.namespace:
            return
        remaining = self.player.getTotalTime() - self.player.getTime()
        if not 0 < remaining <= 45:
            return
        queue = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        size = queue.size()
        if not 0 < size < 200 or queue.getposition() != size - 1:
            return
        tail = queue[size - 1].getPath()
        params = parse_qs(urlsplit(tail).query)
        if params.get('music_radio') != [token] or params.get('videoId') != [video_id]:
            return
        attempt = (token, video_id)
        if self.radio_attempt == attempt:
            return
        self.radio_attempt = attempt
        data = self.instance.serverMusic('mix', {'list': 'RDAMVM' + video_id, 'v': video_id},
                                         quiet=True, expected_profile=backend.request_token)
        if not isinstance(data, dict):
            return
        if (self.stopped.is_set() or read_backend() != backend or not self.player.isPlayingVideo()
                or queue.size() != size or queue.getposition() != size - 1
                or queue[size - 1].getPath() != tail):
            return
        current = self.player.getVideoInfoTag()
        if (current.getUniqueID('tubeer.radio'), current.getUniqueID('tubeer.video')) != attempt:
            return
        from .music_ui import music_tracks
        existing = {video_id}
        for index in range(size):
            query = parse_qs(urlsplit(queue[index].getPath()).query)
            existing.update(query.get('videoId', []))
        tracks = [song for song in music_tracks(data.get('songs')) if song['id'] not in existing]
        for song in tracks[:min(12, 200 - size)]:
            uri = 'plugin://plugin.video.tube_er/?' + urlencode({
                'action': 'play', 'videoId': song['id'], 'music': 'true',
                'music_artist': song.get('artist') or '', 'music_radio': token})
            item = xbmcgui.ListItem(song.get('title') or song['id'])
            item.setProperty('IsPlayable', 'true')
            queue.add(uri, item)

    @staticmethod
    def _sync_enabled():
        return xbmcaddon.Addon('plugin.video.tube_er').getSettings().getBool('history.sync.enabled')

    def _sample(self, backend):
        tag = self.player.getVideoInfoTag()
        video_id = tag.getUniqueID('tubeer.video')
        playback = tag.getUniqueID('tubeer.playback')
        profile = tag.getUniqueID('tubeer.profile')
        if profile != backend.namespace or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id or ''):
            return None
        seconds, duration = int(self.player.getTime()), int(self.player.getTotalTime())
        if not self.player.isPlayingVideo():
            return None
        current = self.player.getVideoInfoTag()
        if (current.getUniqueID('tubeer.video'), current.getUniqueID('tubeer.playback'),
                current.getUniqueID('tubeer.profile')) != (video_id, playback, profile):
            return None
        if (prev := self._last_sample) and prev[0:3] == (backend, playback, video_id):
            meta, resolved_meta = prev[5:]
        else:
            meta = {'id': video_id, 'title': current.getTitle()}
            raw = current.getUniqueID('tubeer.history')
            try:
                resolved_meta = json.loads(raw) if raw and len(raw) <= 6000 else None
            except ValueError:
                resolved_meta = None
        return backend, playback, video_id, seconds, duration, meta, resolved_meta

    def _report(self, sample):
        backend, playback, video_id, seconds, duration, meta, resolved_meta = sample
        report = (backend.request_token, playback, video_id, seconds, duration)
        if report == self.last_report or read_backend() != backend or not self._sync_enabled():
            return True
        try:
            saved = self.instance.recordWatch(video_id, seconds, duration, meta=meta,
                                              resolved_meta=resolved_meta, expected_profile=backend.request_token)
        except Exception as error:
            xbmc.log('[TUBE.ER history] ' + type(error).__name__, xbmc.LOGWARNING)
            return False
        if saved:
            self.last_report = report
            return True
        return False

    def audio_tick(self):
        if not self.player.isPlayingAudio() or not self._sync_enabled():
            self._music_sample = None
            return
        from .resource_proxy import playing_audio_id
        uri = self.player.getPlayingFile()
        identifier = playing_audio_id(uri)
        if not identifier:
            self._music_sample = None
            return
        backend = read_backend()
        if backend.kind != 'tubehaus':
            return
        seconds = self.player.getTime()
        key = (backend.namespace, identifier)
        previous = self._music_sample
        if not previous or previous[0] != key:
            self._music_sample = (key, seconds, False, 0)
            return
        if previous[2] or seconds < 5 or seconds <= previous[1] or monotonic() < previous[3]:
            return
        tag = self.player.getMusicInfoTag()
        row = dict(id=identifier, title=tag.getTitle(), artist=tag.getArtist(),
                   album=tag.getAlbum(), len=tag.getDuration())
        current = getattr(getattr(self.instance, 'audio_session', None), 'current', None)
        if isinstance(current, tuple) and current[0] == uri and current[1] is not None:
            row = current[1][current[2]]
        if self.player.getPlayingFile() != uri or read_backend() != backend or not self._sync_enabled():
            return
        self._music_sample = (key, seconds, False, monotonic() + 30)
        if self.instance.connectSave('recent', row, expected_profile=backend.request_token):
            self._music_sample = (key, seconds, True, 0)

    def tick(self):
        playing = self.player.isPlayingVideo()
        previous = self._last_sample
        if not playing and previous is None and self._pending_final is None:
            return
        backend = read_backend()
        if backend.kind != 'tubehaus' or not self._sync_enabled():
            self._last_sample = self.last_report = self._pending_final = None
            self._next_report = 0
            return
        sample = self._sample(backend) if playing else None
        now = monotonic()

        if self._pending_final is not None:
            retry_at, pending = self._pending_final
            if pending[0] != backend or (sample is not None and sample[2] == pending[2]):
                # A fresh playback of the same video supersedes the old position.
                self._pending_final = None
            elif now >= retry_at:
                self._pending_final = None
                # Skip the retry if the current playback identity cannot be verified.
                if not playing or sample is not None:
                    self._report(pending)

        self._last_sample = sample
        if previous and (sample is None or previous[:3] != sample[:3]):
            # Use only the last verified sample. A replay of the same ID owns its new position.
            if sample is None or (previous[0], previous[2]) != (sample[0], sample[2]):
                if not self._report(previous):
                    self._pending_final = monotonic() + 6, previous
            self.last_report = None
            self._next_report = now + 15 if sample else 0
        if sample and not self._next_report:
            self._next_report = now + 12
        if sample and now >= self._next_report:
            self._next_report = now + 15
            self._report(sample)

    def start(self):
        def run():
            next_radio = monotonic() + 15
            next_history = 0
            next_warning = 0
            while not self.stopped.is_set():
                self.playback_started.wait(0.7)
                self.playback_started.clear()
                if self.stopped.is_set():
                    break
                try:
                    self.instance.audio_session.tick(self.player, self.instance.backend)
                    self.instance.audio_session.repair_queue(self.player, self.instance.backend)
                except Exception as error:
                    if monotonic() >= next_warning:
                        xbmc.log('[TUBE.ER Connect] ' + type(error).__name__, xbmc.LOGWARNING)
                        next_warning = monotonic() + 60
                if monotonic() < next_history:
                    continue
                next_history = monotonic() + 3
                try:
                    self.tick()
                    self.audio_tick()
                except Exception:
                    # Shutdown, player changes and temporary server outages are recoverable.
                    pass
                if monotonic() >= next_radio:
                    next_radio = monotonic() + 15
                    try:
                        self.extend_radio()
                    except Exception:
                        pass
        self.thread = threading.Thread(target=run, name='TUBEHAUS-history', daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stopped.set()
        self.playback_started.set()
        if self.thread is not None:
            self.thread.join(timeout=3)
