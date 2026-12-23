"""Per-profile audio queue. Kodi can discard the playlist during plugin resolution."""

from collections import OrderedDict
from functools import lru_cache
from threading import RLock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import xbmc
import xbmcgui

from .backend import read_backend
from .connect_artist import local_artist, playback_credit
from .connect_display import item, populate

RESUME = 'tubeer.connect.resume'


class AudioSession:
    def __init__(self):
        self.lock = RLock()
        self.songs = OrderedDict()
        self._local_artist = lru_cache(maxsize=128)(lambda name, bucket: local_artist(name))
        self.pending = self.last = self.current = self.active = None
        self.last_check = 0
        self.queue_state = None
        self.scan_paths = []
        self.scan_songs = []
        self.queue_cursor = 0
        self.queue_recheck = 0
        self.next_probe = 0.0
        self.prefetched = None

    def remember(self, songs):
        with self.lock:
            for song in songs:
                key = song['id']
                previous = self.songs.get(key)
                if previous:
                    song = dict(song)
                    for field in ('artist', 'artistId', 'album', 'albumArtist', 'year', 'genre', 'len', 'description'):
                        if not song.get(field) and previous.get(field):
                            song[field] = previous[field]
                    if (not song.get('musicbrainzartistid') and previous.get('musicbrainzartistid')
                            and song.get('artist') == previous.get('artist')):
                        song['musicbrainzartistid'] = previous['musicbrainzartistid']
                    if song.get('title') in ('', key, key + '.m4a') and previous.get('title'):
                        song['title'] = previous['title']
                self.songs[key] = song
                self.songs.move_to_end(song['id'])
            while len(self.songs) > 1024:
                self.songs.popitem(last=False)

    def restore_titles(self, instance, backend, songs, *, cached_only=False):
        # Old remote history entries may consist of just an ID. Work on
        # normalized rows, never mutate the account or the cached mstate.
        missing = []
        with self.lock:
            for song in songs:
                key = song['id']
                cached = self.songs.get(key)
                if cached:
                    for field in ('artist', 'artistId', 'album', 'albumArtist', 'year', 'genre', 'len', 'description'):
                        if not song.get(field) and cached.get(field):
                            song[field] = cached[field]
                if song['title'] not in (key, key + '.m4a'):
                    continue
                if cached and cached.get('title') not in (None, '', key, key + '.m4a'):
                    for field in ('title', 'artist', 'artistId', 'len', 'album', 'albumArtist'):
                        if cached.get(field):
                            song[field] = cached[field]
                else:
                    missing.append(song)
        if not missing:
            return
        native = instance.native
        if native is None or instance.audio_session is not self or backend != instance.backend or backend != read_backend():
            return
        # Existing playlist cache limits cold misses to four, with two workers.
        videos = [{'videoId': row['id'], 'title': row['id']} for row in missing]
        native._resolve_playlist_titles(videos, uncached_limit=0 if cached_only else 4)
        if backend != instance.backend or instance.native is not native or backend != read_backend():
            return
        from .connect_ui import tracks

        for song, metadata in zip(missing, tracks(videos)):
            if metadata['id'] == song['id'] and metadata['title'] != song['id']:
                song['title'] = metadata['title']
                for field in ('artist', 'artistId', 'len'):
                    if not song.get(field):
                        song[field] = metadata[field]

    def plan(self, instance, mode, identifier, query, shelf, alternate, *, via_loopback=False):
        from .connect_ui import browse

        backend = instance.backend
        offset = 0
        if mode in ('resume', 'handoff'):
            with self.lock:
                saved = self.last
            if not saved:
                return None
            songs, position, offset = saved
            if mode == 'resume':
                songs = songs[position:]
        else:
            if not mode.endswith(('_all', '_shuffle')) or mode.rsplit('_', 1)[0] not in (
                'playlist',
                'likes',
                'recent',
                'search',
                'shelf',
                'artist',
                'album',
                'mix',
                'quick',
            ):
                return None
            if mode.startswith('search_') and not query.strip():
                return None
            songs = browse('', kind=mode, id=identifier, q=query, shelf=shelf, collect=instance)
        if not songs or not all(isinstance(s, dict) and s.get('id') for s in songs):
            return None
        if mode.startswith(('recent_', 'likes_')):
            self.restore_titles(instance, backend, songs, cached_only=True)
        options = {'via_loopback': True} if via_loopback else {}
        paths = []
        for start in range(0, len(songs), 200):
            batch = songs[start : start + 200]
            urls = instance.connectURLs(
                [s['id'] for s in batch], start, False, alternate, expected_profile=backend.request_token, **options
            )
            if not urls or len(urls) != len(batch):
                return None
            paths.extend(urls)
        if backend != read_backend() or instance.audio_session is not self:
            return None
        self.remember(songs)
        from .resource_proxy import prefetch_audio
        prefetch_audio(paths[position if mode == 'handoff' else 0])
        if mode == 'handoff':
            # Do not arm the Player.Open callback: the explicit Kodi action
            # installs the complete queue and starts directly at this index.
            return {'paths': paths, 'songs': songs, 'index': position, 'seconds': offset}
        with self.lock:
            self.pending = (monotonic() + 60, paths, songs, offset)
        return {'path': paths[0], 'song': songs[0]}

    def _save(self, songs, index, seconds, backend):
        with self.lock:
            self.last = (songs, index, max(0, seconds))
        xbmcgui.Window(10000).setProperty(RESUME, backend.namespace)

    def repair_queue(self, player, backend):
        # Yatse can rebuild a list a few songs at a time while the first is playing.
        if not self.current or not player.isPlayingAudio() or player.getPlayingFile() != self.current[0]:
            self.queue_state = None
            return
        queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        size = queue.size()
        if size < 2:
            self.queue_state = None
            return
        index = queue.getposition()
        state = (self.current[0], size, index)
        now = monotonic()
        if 0 <= index < size - 1 and (state != self.queue_state or now >= self.next_probe):
            self.next_probe = now + 5
            duration = player.getTotalTime()
            if (state != self.queue_state or
                    (isinstance(duration, (float, int)) and (duration <= 0 or duration - player.getTime() <= 60))):
                upcoming = queue[index + 1].getPath()  # pyright: ignore[reportIndexIssue]
                if upcoming and backend == read_backend() and (not self.prefetched
                        or self.prefetched[0] != upcoming or self.prefetched[1] <= now):
                    from .resource_proxy import prefetch_audio
                    if prefetch_audio(upcoming):
                        self.prefetched = (upcoming, now + 30)
        if state != self.queue_state:
            self.queue_cursor = 0
            self.queue_state = state
        elif self.queue_cursor >= size:
            if now < self.queue_recheck:
                return
            self.queue_cursor = 0
        if backend != read_backend():
            return
        from .resource_proxy import queue_identifier

        identify = queue_identifier()
        if not identify:
            return
        active = self.active
        if not self.queue_cursor:
            self.scan_paths, self.scan_songs = [], []
        # Bound Kodi calls per tick. No HTTP, DB reads, playlist clears or seeks.
        for pos in range(self.queue_cursor, min(size, self.queue_cursor + 40)):
            if queue.size() != size:
                self.queue_state = None
                return
            entry = queue[pos]  # pyright: ignore[reportIndexIssue]
            path = entry.getPath()
            identifier = identify(path)
            if not identifier:
                continue
            with self.lock:
                song = self.songs.get(identifier)
            if active and pos < len(active[0]) and active[0][pos] == path:
                song = active[1][pos]
            # Reuse the tag repair pass. Never store opaque paths in the saved
            # handoff and never silently drop an unknown or non-Connect entry.
            tag = entry.getMusicInfoTag()
            if not song or not song.get('title'):
                title = tag.getTitle()
                artist = tag.getArtist()
                song = {'id': identifier, 'title': title if isinstance(title, str) and title else identifier,
                        'artist': artist if isinstance(artist, str) else '', 'len': 0}
            self.scan_paths.append(path)
            self.scan_songs.append(dict(song, track=pos + 1))
            if song['title'] == identifier:
                continue
            if (
                tag.getTitle() == song['title']
                and entry.getArt('thumb')
                and tag.getArtist() == song['artist']
            ):
                continue
            if entry.getPath() == path:
                populate(entry, song if song.get('track') else dict(song, track=pos + 1), path)
        self.queue_cursor += 40
        self.queue_recheck = now + 15
        if (self.queue_cursor >= size and len(self.scan_paths) == size and 0 <= index < size
                and self.scan_paths[index] == state[0] and queue.getposition() == index and queue.size() == size
                and player.getPlayingFile() == state[0] and backend == read_backend()):
            self.active = (self.scan_paths, self.scan_songs)
            self.current = (state[0], self.scan_songs, index)
            self._save(self.scan_songs, index, player.getTime(), backend)

    def tick(self, player, backend):
        from .resource_proxy import playing_audio_id, playing_audio_metadata

        if not player.isPlayingAudio():
            self.current = None
            return
        uri = player.getPlayingFile()
        with self.lock:
            if self.pending and self.pending[0] < monotonic():
                self.pending = None
            pending = self.pending
        if self.current and self.current[0] == uri and not pending:
            if self.current[1] is not None and monotonic() - self.last_check > 2 and backend == read_backend():
                self.last_check = monotonic()
                self._save(self.current[1], self.current[2], player.getTime(), backend)
            return
        identifier = playing_audio_id(uri)
        if not identifier or backend != read_backend():
            self.current = None
            return
        queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        index = queue.getposition()
        # A Yatse Player.Open(file) can start signed audio outside playlist 0.
        current = queue[index] if 0 <= index < queue.size() else None  # pyright: ignore[reportIndexIssue]
        path = current.getPath() if current is not None else ''
        plugin_action = path.startswith('plugin://plugin.video.tube_er/') and parse_qs(
            urlsplit(path).query
        ).get('action') == ['connect_play']
        in_queue = path == uri or plugin_action or (
            current is not None and current.getMusicInfoTag().getURL() == uri)
        seconds = player.getTime()
        if in_queue and pending and pending[1][0] == uri:
            _, paths, songs, offset = pending
            if player.getPlayingFile() != uri or backend != read_backend():
                return
            with self.lock:
                if self.pending is not pending:
                    return
                self.pending = None
            # Player.Open clears the queue *after* setResolvedUrl. Populate it only
            # once the exact signed first track is playing, including its real path.
            if not plugin_action and queue.size() > 1:
                # A remote has already started filling the queue with its own selection.
                # Never append the same plan again or replace a user-selected order.
                self.active = (paths, songs)
                self.current = None
                return
            if index != 0:
                queue.clear()
                for url, song in zip(paths, songs):
                    queue.add(url, item(song, url))
                player.play(queue, startpos=0)
                return
            if queue.size() != 1:
                queue.clear()
                queue.add(uri, item(songs[0], uri))
            else:
                current.setPath(uri)
                current.setProperty('ForceResolvePlugin', 'false')
            for url, song in zip(paths[1:], songs[1:]):
                queue.add(url, item(song, url))
            if offset > 1:
                player.seekTime(float(offset))
                seconds = offset
            self.active = (paths, songs)
        active = self.active
        complete = in_queue
        if in_queue and active and len(active[0]) == queue.size() and index < len(active[0]) and active[0][index] == uri:
            songs = active[1]
        else:
            # Playlist.Add(file) from a remote often carries no tags at all.
            with self.lock:
                known = self.songs.get(identifier)
            info = playing_audio_metadata(uri) or {}
            song = dict(known or info)
            if info.get('title') and song.get('title') in (None, '', identifier, identifier + '.m4a'):
                song['title'] = info['title']
            if info.get('music_artist') and song.get('artist') != info['artist']:
                # A single music credit is more specific than the video channel.
                if song.get('albumArtist') == song.get('artist'):
                    song['albumArtist'] = ''
                song['artist'] = info['artist']
                song['musicbrainzartistid'] = info.get('musicbrainzartistid', [])
            for field in ('artist', 'album', 'albumArtist', 'year', 'genre'):
                if not song.get(field) and info.get(field):
                    song[field] = info[field]
            if not song.get('musicbrainzartistid') and song.get('artist') == info.get('artist'):
                song['musicbrainzartistid'] = info.get('musicbrainzartistid', [])
            tag = player.getMusicInfoTag() if not song.get('title') or not song.get('artist') else None
            if not song.get('title'):
                song['title'] = tag.getTitle() or identifier
            if not song.get('artist') and tag is not None:
                song['artist'] = tag.getArtist() or ''
            song['id'] = identifier
            if in_queue and not song.get('track') and queue.size() > 1:
                song['track'] = index + 1
            song.setdefault('artist', '')
            song['len'] = int(song.get('len') or player.getTotalTime() or 0)
            songs = [song]
            # Keep the previous complete snapshot until repair_queue has read
            # every item of the new queue. Resuming a partial snapshot loses tracks.
            complete = in_queue and queue.size() == 1
            index = 0
        if player.getPlayingFile() != uri or backend != read_backend():
            return
        song = songs[index]
        # GUI_MSG_UPDATE_ITEM matches on path. A decoded plugin item can
        # retain its plugin path in Kodi even when getPlayingFile() is HTTP.
        credited = playback_credit(song, lambda name: self._local_artist(name, int(monotonic() // 60)))
        if player.getPlayingFile() != uri or backend != read_backend():
            return
        updated = item(credited, uri, playback=True)
        player.updateInfoTag(updated)
        self.current = (uri, songs if complete else None, index)
        if complete:
            self._save(songs, index, seconds, backend)
