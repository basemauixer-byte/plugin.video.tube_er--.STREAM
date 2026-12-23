"""TubeHaus Music/Radio: server topic shelves, search, albums, artists and mixes."""
from nuttig.sf_context_style import items as _sf_cm_items, labels as _sf_cm_labels
import re
from random import shuffle
from urllib.parse import urlencode
from uuid import uuid4

import xbmc
import xbmcgui
from iapc import Client
from nuttig import localizedString

from .backend import read_backend
from .connect_menu import YOUTUBE_MUSIC_CHARTS, bracket_label, menu_label
from .database import db
from .extract import IVVideo, IVPlaylist
from .items import Video, Playlist, download_audio_menu, search_folder_label
from .presentation import get_art, art_options
from . import render_context
from .artwork import select_video_artwork, resolve_video_artworks, thumbnail_selection
from .utils import show_notification


NEW_MUSIC_VIDEO_QUERY = 'New Music Videos'

CHART_SEARCHES = (
    ('GLOBALS', 'YouTube Music Top 100 Music Videos Global'),
    ('GERMANY', 'YouTube Music Top 100 Music Videos Germany'),
    ('SLOVAKIA', 'YouTube Music Top 100 Music Videos Slovakia'),
)
FEATURED_IDS = {playlist_id for _, playlist_id in YOUTUBE_MUSIC_CHARTS}
CHART_TITLE = re.compile(r'\b(?:žebříč\w*|charts?|top\s+(?:\d+|music|songs|tracks|videos)|nejlepších)\b', re.I)


def play_label(title, *, color='limegreen'):
    return (f'[COLOR white]|[/COLOR][COLOR limegreen]►[/COLOR]'
            f'[COLOR {color}][B]  PLAY  [/COLOR][COLOR white][ {title} ][/B][/COLOR]')


def music_shelves(data):
    shelves = data.get('shelves') if isinstance(data, dict) and not data.get('error') else None
    seen = set()
    for index, entry in enumerate(shelves if isinstance(shelves, list) else ()):
        if not isinstance(entry, dict):
            continue
        title = entry.get('title')
        title = ' '.join(title.upper().split()) if isinstance(title, str) else ''
        if title in ('ARTIST ON THE RISE TRENDING', 'ARTIST ON THE RISE, TRENDING'):
            title = 'ARTIST ON THE RISE - TRENDING'
        if title and title in seen:
            continue
        if title:
            seen.add(title)
        yield index, title, entry.get('items')


def music_tracks(entries, *, exclude='', limit=200):
    tracks = []
    seen = {exclude}
    for song in entries if isinstance(entries, list) else ():
        video_id = song.get('id') if isinstance(song, dict) else None
        if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id) or video_id in seen:
            continue
        if any(song.get(key) is not None and not isinstance(song[key], str)
               for key in ('title', 'artist', 'artistId', 'art')):
            continue
        tracks.append(song)
        seen.add(video_id)
        if len(tracks) >= limit:
            break
    return tracks


def mix_tracks(entries, recent, *, exclude='', limit=200):
    def identity(song):
        title = ' '.join((song.get('title') or '').casefold().split())
        artist = ' '.join((song.get('artist') or '').casefold().split())
        return (title, artist) if title and artist else song['id']

    played_ids = {song['id'] for song in recent}
    played_titles = {identity(song) for song in recent}
    tracks = music_tracks(entries, exclude=exclude)
    tracks.sort(key=lambda song: song['id'] in played_ids or identity(song) in played_titles)
    unique = {}
    for song in tracks:
        unique.setdefault(identity(song), song)
    return list(unique.values())[:limit]


def song_video(song, base):
    video_id = song.get('id', '')
    duration = song.get('len')
    thumb = (base + '/api/p/yt/music/img?' + urlencode({'u': song['art']})
             if song.get('art') else f'https://i.ytimg.com/vi/{video_id}/mqdefault.jpg')
    return {'type': 'video', 'music': True, 'videoId': video_id, 'title': song.get('title') or video_id,
            'author': song.get('artist') or '', 'authorId': song.get('artistId') or '',
            'lengthSeconds': duration if isinstance(duration, int) and duration > 0 else 0,
            'videoThumbnails': [{'quality': 'high', 'url': thumb}]}


def music_artwork(video, quality, background):
    artwork = select_video_artwork(video.get('videoThumbnails'), quality,
                                   background=background == 'video')
    video_id = video.get('videoId')
    if quality == 'local' or not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        return artwork
    wide = f'https://i.ytimg.com/vi/{video_id}/mqdefault.jpg'
    thumbnail = wide if quality == 'economy' else f'https://i.ytimg.com/vi/{video_id}/hqdefault.jpg'
    artwork.setdefault('thumb', thumbnail)
    artwork.setdefault('landscape', wide)
    if background == 'video':
        artwork.setdefault('fanart', artwork['landscape'])
    return artwork


def remember_music(backend, song):
    key = backend.namespace + ':music_recent'
    recent = music_tracks([song, *music_tracks(db.get_cache(key))], limit=50)
    db.set_cache(key, recent, 90 * 86400)


class MusicUI:
    def __init__(self, plugin):
        self.plugin, self.client = plugin, Client().instance

    def url(self, action='tubehaus_music', **kwargs):
        return self.plugin.url + '?' + urlencode({'action': action, **kwargs})

    @staticmethod
    def menu_item(label, art_id, cover_id=''):
        item = xbmcgui.ListItem(label, offscreen=True)
        if cover_id:
            options = render_context.value('music.menu.art', art_options)
            quality, _, background = options
            artwork = music_artwork({'videoId': cover_id}, quality, background)
            art = get_art(art_id, artwork.get('thumb'), artwork.get('fanart'), options=options)
        else:
            art = get_art(art_id)
        item.setArt(art)
        for key in ('fanart_image', 'extrafanart_1'):
            item.setProperty(key, art.get('fanart', ''))
        return item

    def folder(self, title, kind, *, styled=False, art_id='MUSIC', cover_id='', **kwargs):
        item = self.menu_item(title if styled else menu_label(title), art_id, cover_id)
        return self.url(kind=kind, **kwargs), item, True

    def button(self, title, *, styled=False, art_id='RADIO', **kwargs):
        item = self.menu_item(title if styled else menu_label(title), art_id)
        return self.url('tubehaus_radio', **kwargs), item, False

    def recommendation_seeds(self, state):
        seen = set()
        for song in music_tracks(state.get('recent')):
            title = song.get('title') or song['id']
            artist = song.get('artist') or ''
            name = f'{artist}  :  {title}' if artist and artist.casefold() not in title.casefold() else title
            key = name.casefold()
            if key not in seen:
                seen.add(key)
                yield song['id'], name.upper()
                if len(seen) == 8:
                    break

    def recommendation_tracks(self, backend, *, include_mixes=False, refresh=False):
        options = {'refresh': True} if refresh else {}
        state = self.state(backend, **options)
        seeds = list(self.recommendation_seeds(state))
        tracks = []
        for video_id, _ in seeds if include_mixes else seeds[:1]:
            if read_backend() != backend:
                return []
            tracks.extend(self.optional(
                lambda: self.discovery_tracks('quick', video_id, backend, **options), []))
        if not tracks:
            tracks = music_tracks(state.get('likes'), limit=6)
        data = self.optional(lambda: self.client.serverTopic(
            'music', quiet=True, expected_profile=backend.request_token, **options), None)
        if read_backend() != backend:
            return []
        for items in (items for _, title, items in music_shelves(data)
                      if isinstance(items, list) and not CHART_TITLE.search(title)):
            tracks.extend({'id': raw['videoId'], 'title': raw.get('title'), 'artist': raw.get('author'),
                           'artistId': raw.get('authorId'), 'len': raw.get('lengthSeconds')}
                          for raw in items[:3] if isinstance(raw, dict) and raw.get('videoId')
                          and raw.get('type', 'video') == 'video')
        return mix_tracks(tracks, music_tracks(state.get('recent')))

    @staticmethod
    def tip_actions(*, context=False):
        return (
            (localizedString(60208 if context else 49965), {'kind': 'all_tips'}),
            ('PŘEHRÁT NÁHODNĚ' if context else 'PŘEHRÁT : NÁHODNÉ POŘADÍ',
             {'kind': 'all_tips', 'mode': 'shuffle'}),
            ('PŘEHRÁT VŠECHNO' if context else 'PŘEHRÁT : SKLADBY A PLAYLISTY',
             {'kind': 'all_tips', 'mode': 'expanded'}),
        )

    def add_play_actions(self, row, actions):
        row[1].addContextMenuItems(_sf_cm_items([
            (label, f"RunPlugin({self.url('tubehaus_radio', **params)})")
            for label, params in actions]))
        return row

    @staticmethod
    def _check_response(data, *fields):
        # Generic API reads preserve raw replies. Missing containers and error
        # envelopes must not become successful empty music directories.
        if (not isinstance(data, dict) or data.get('error')
                or not any(isinstance(data.get(field), list) for field in fields)):
            raise ValueError('Invalid music response')

    def state(self, backend, *, refresh=False):
        local = music_tracks(db.get_cache(backend.namespace + ':music_recent'))
        data = self.optional(lambda: self.client.serverMusic(
            'state', refresh=refresh, expected_profile=backend.request_token), None)
        data = data if isinstance(data, dict) else {}
        return dict(data, recent=music_tracks(local + music_tracks(data.get('recent'))))

    @staticmethod
    def optional(load, default):
        try:
            return load()
        except Exception as error:
            xbmc.log('[TUBE.ER music preview] ' + type(error).__name__, xbmc.LOGWARNING)
            return default

    def discovery_tracks(self, kind, video_id, backend, *, refresh=False):
        if kind == 'quick':
            if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
                return []
            key = backend.namespace + ':music_mix:' + video_id
            tracks = None if refresh else db.get_cache(key)
            if not isinstance(tracks, list):
                data = self.optional(lambda: self.client.serverMusic(
                    'mix', {'list': 'RDAMVM' + video_id, 'v': video_id}, quiet=True,
                    refresh=refresh, expected_profile=backend.request_token), None)
                tracks = music_tracks(data.get('songs'), exclude=video_id) if isinstance(data, dict) else []
                if not tracks:
                    tracks = self.related_tracks(video_id, backend)
                if read_backend() != backend:
                    return []
                db.set_cache(key, tracks, 300 if tracks else 60)
            recent = music_tracks(db.get_cache(backend.namespace + ':music_recent'))
            return mix_tracks(tracks, recent, exclude=video_id, limit=20)
        return music_tracks(self.state(backend).get(kind))

    def related_tracks(self, video_id, backend):
        from .recommendations import candidates

        data = self.optional(lambda: self.client.rawVideo(
            video_id, expected_profile=backend.request_token), None)
        if read_backend() != backend or not isinstance(data, dict):
            return []
        related = candidates(data.get('recommendedVideos'), limit=25)
        tracks = [{'id': row['videoId'], 'title': row.get('title'), 'artist': row.get('author'),
                   'artistId': row.get('authorId'), 'len': row.get('lengthSeconds')}
                  for row in related if row['videoId'] != video_id]
        if tracks:
            return tracks
        artist = data.get('author')
        if not isinstance(artist, str) or not artist.strip():
            return []
        result = self.optional(lambda: self.client.serverMusic(
            'search', {'q': artist}, quiet=True, expected_profile=backend.request_token), None)
        return music_tracks(result.get('songs'), exclude=video_id) if isinstance(result, dict) else []

    def play_tracks(self, tracks, backend, *, radio=False):
        videos = [song_video(song, backend.url) for song in tracks]
        if radio:
            token = uuid4().hex
            for video in videos:
                video['music_radio'] = token
        return self.plugin._play_generated_playlist(videos, profile=backend.namespace,
                                                     cancelled=lambda: read_backend() != backend)

    def topic_cards(self, items, limit=200, seen=None):
        rows = []
        quality, _, background = art_options()
        seen = set() if seen is None else seen
        for raw in items if isinstance(items, list) else ():
            if not isinstance(raw, dict) or raw.get('type', 'video') not in ('playlist', 'video'):
                continue
            playlist = raw.get('type') == 'playlist'
            identifier = raw.get('playlistId' if playlist else 'videoId')
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                continue
            if playlist:
                item = Playlist(IVPlaylist(raw)).getItem(self.plugin.url)
                path = self.url('playlist', playlistId=identifier, music='true')
                item.setPath(path)
                rows.append((path, item, True))
            else:
                artwork = music_artwork(raw, quality, background)
                try:
                    item = Video(IVVideo(raw, artwork=artwork)).getItem(self.plugin.url)
                except Exception as error:
                    xbmc.log('[TUBE.ER music card] ' + type(error).__name__, xbmc.LOGWARNING)
                    item = self.plugin._create_listitem_for_video(raw, artwork)
                item.setLabel('[UPPERCASE]' + item.getLabel() + '[/UPPERCASE]')
                item.addContextMenuItems(_sf_cm_items([(localizedString(49999), 'RunPlugin('
                    + self.url('tubehaus_radio', videoId=raw['videoId']) + ')')]))
                rows.append((self.url('play', videoId=raw['videoId'], music='true',
                                      music_artist=raw.get('author') or ''), item, False))
            seen.add(identifier)
            if len(rows) >= limit:
                break
        return sorted(rows, key=lambda row: not row[2])

    @thumbnail_selection()
    def songs(self, songs, *, backend=None, uppercase=True):
        selected = backend if backend is not None else read_backend()
        if read_backend() != selected:
            return []
        rows = []
        videos = [song_video(song, selected.url) for song in songs]
        quality, _, background = art_options()
        artworks = [music_artwork(video, quality, background) for video in videos]
        try:
            artworks = resolve_video_artworks(
                artworks, lambda urls: self.client.resourceUrls(urls, expected_profile=selected.request_token),
                cancelled=lambda: read_backend() != selected)
        except Exception as error:
            xbmc.log('[TUBE.ER music] artwork unavailable: ' + type(error).__name__, xbmc.LOGWARNING)
            artworks = [{} for _ in videos]
        from .connect_display import menu_item
        menu_labels = None
        for video, artwork in zip(videos, artworks):
            try:
                item = Video(IVVideo(video, artwork=artwork)).getItem(self.plugin.url)
            except Exception as error:
                xbmc.log('[TUBE.ER music item] ' + type(error).__name__, xbmc.LOGWARNING)
                item = self.plugin._create_listitem_for_video(video, artwork)
            if uppercase:
                item.setLabel('[UPPERCASE]' + item.getLabel() + '[/UPPERCASE]')
            if menu_labels is None:
                menu_labels = (localizedString(49999), localizedString(48250))
            item.addContextMenuItems(_sf_cm_items([
                menu_item(self.plugin.url, selected, {'id': video['videoId'], 'title': video['title'],
                          'artist': video['author'], 'len': video['lengthSeconds']}),
                (menu_labels[0], 'RunPlugin(' + self.url('tubehaus_radio', videoId=video['videoId']) + ')'),
                (menu_labels[1], 'RunPlugin(' + self.url('server_manage', op='lyrics',
                    videoId=video['videoId'], title=video['title'], artist=video['author'],
                    length=video['lengthSeconds']) + ')')]))
            rows.append((self.url('play', videoId=video['videoId'], music='true', music_artist=video['author']),
                         item, False))
        return rows if read_backend() == selected else []

    def widget_cards(self, selected, *, refresh=False, source='topic'):
        hours = min(72, max(1, self.plugin._safe_get_int('home.music_widget.refresh_hours', 12)))
        key = f'{selected.namespace}:music_widget_v1:{hours}'
        if source == 'tips':
            key += ':tips:v2'
        saved = db.get_cache(key)
        if isinstance(saved, list) and not refresh:
            return saved

        if source == 'tips':
            tracks = self.recommendation_tracks(selected, refresh=refresh)
            cards = [song_video(song, selected.url) for song in tracks[:30]]
            if read_backend() != selected:
                return []
            if cards or not saved:
                db.set_cache(key, cards, hours * 3600 if cards else 300)
            return cards

        options = {'expected_profile': selected.request_token}
        if refresh:
            options['refresh'] = True
        data = self.optional(lambda: self.client.serverTopic('music', quiet=True, region='US', **options), None)
        if read_backend() != selected:
            return []
        groups = [[raw for raw in items if isinstance(raw, dict) and raw.get('videoId')
                   and raw.get('type', 'video') == 'video']
                  for _, _, items in music_shelves(data) if isinstance(items, list)]
        ranked = {}
        for index in range(30):
            for group in groups:
                if index < len(group):
                    raw = group[index]
                    identifier = raw['videoId']
                    if isinstance(identifier, str) and re.fullmatch(r'[A-Za-z0-9_-]{11}', identifier):
                        ranked.setdefault(identifier, raw)
        cards = list(ranked.values())[:30]
        if not cards:
            featured = self.optional(lambda: self.client.musicStarter(30, **options), None)
            cards = featured.get('videos') if isinstance(featured, dict) else []
        if read_backend() != selected:
            return []
        if cards:
            db.set_cache(key, cards, hours * 3600)
            return cards
        if not saved:
            # Short retry interval when both sources are empty or unavailable.
            db.set_cache(key, [], 300)
        return []

    def add_widget_refresh(self, rows, **target):
        menu = _sf_cm_items([(localizedString(50008), 'RunPlugin(' +
                              self.url('refresh_music_recommendations', **target) + ')')])
        for _, item, _ in rows:
            item.addContextMenuItems(menu)

    def refresh_widget(self, target='widget', video_id='', source='topic'):
        selected = read_backend()
        if selected.kind != 'tubehaus':
            return False
        if target == 'widget':
            rows = self.widget_cards(selected, refresh=True, source=source)
        elif target == 'tips':
            rows = self.recommendation_tracks(selected, refresh=True)
        elif target == 'mix':
            rows = self.discovery_tracks('quick', video_id, selected, refresh=True)
        else:
            return False
        if read_backend() != selected or not rows:
            show_notification(localizedString(49985))
            return False
        xbmc.executebuiltin('Container.Refresh')
        return True

    @render_context.directory_items()
    @thumbnail_selection()
    def widget(self, limit, *, refresh=False, source='topic', preview=False, page=1, more=False):
        selected = read_backend()
        if selected.kind != 'tubehaus':
            return self.plugin.addDirectory([], widgets=not preview)
        default_limit = self.plugin._safe_get_int('home.music_widget.limit', 20)
        try:
            limit = int(limit) if limit is not None else default_limit
        except (TypeError, ValueError):
            limit = default_limit
        limit = min(30, max(1, limit))
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1
        more = more and limit > 1
        options = {'source': 'tips'} if source == 'tips' else {}
        cards = self.widget_cards(selected, refresh=refresh, **options)
        if read_backend() != selected:
            return False
        if not cards:
            recent = music_tracks(db.get_cache(selected.namespace + ':music_recent'), limit=30)
            cards = [song_video(song, selected.url) for song in recent]
        start = (page - 1) * (limit - int(more))
        has_next = more and len(cards) - start > limit
        capacity = limit - int(has_next)
        rows = self.widget_rows(cards[start:start + capacity], capacity)
        self.add_widget_refresh(rows, **options)
        if has_next:
            target = self.url('music_recommendations', **options, limit=limit,
                              page=page + 1, preview='true', widget_more='true')
            item = self.menu_item(localizedString(30002), 'NEXT')
            item.setProperty('tubeer.navigation', 'true')
            item.setProperty('SpecialSort', 'bottom')
            rows.append((target, item, True))
        return read_backend() == selected and self.plugin.addDirectory(rows, widgets=not preview)

    def widget_rows(self, cards, limit):
        quality, poster_style, background = art_options()
        rows = []
        for raw in cards:
            video_id = raw.get('videoId') if isinstance(raw, dict) else None
            if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
                continue
            art = music_artwork(raw, quality, background)
            item = self.plugin._create_listitem_for_video(dict(raw, music=True), art)
            item.setLabel('[UPPERCASE]' + item.getLabel() + '[/UPPERCASE]')
            if poster_style == 'thumbnail' and art.get('thumb'):
                item.setArt({'square': art['thumb']})
                item.setProperty('override_square', art['thumb'])
            item.addContextMenuItems(_sf_cm_items([
                (localizedString(49999), 'RunPlugin(' + self.url('tubehaus_radio', videoId=video_id) + ')'),
                (localizedString(48250), 'RunPlugin(' + self.url('server_manage', op='lyrics',
                    videoId=video_id, title=raw.get('title') or video_id, artist=raw.get('author') or '',
                    length=raw.get('lengthSeconds') or 0) + ')')]))
            rows.append((item.getPath(), item, False))
            if len(rows) >= limit:
                break
        return rows

    @render_context.directory_items()
    @thumbnail_selection()
    def browse(self, kind='home', q='', id='', videoId='', shelf='', **kwargs):
        playlist_id = kwargs.get('list', '')
        selected = read_backend()
        # Only fixed route names are written; search queries and account data
        # must not leak into the Kodi log.
        known_kinds = {'home', 'recommended', 'all_tips', 'titles', 'generated', 'charts', 'videos',
                       'chart_search', 'new_music_video', 'livestream', 'quick', 'last', 'recent',
                       'likes', 'topic', 'search', 'mix', 'album', 'artist'}
        safe_kind = kind if isinstance(kind, str) and kind in known_kinds else 'unknown'
        if selected.kind != 'tubehaus':
            xbmc.log(f'[TUBE.ER music] {safe_kind}: TubeHaus backend is not active', xbmc.LOGWARNING)
            return False
        rows = []
        try:
            if kind == 'home':
                rows = [
                    self.folder(bracket_label('PROHLEDÁVAT HUDBU', 'orange'), 'search', styled=True, art_id='SEARCH'),
                    self.folder(bracket_label('HUDBA  DOPORUČENÉ', 'red'), 'recommended',
                                styled=True, art_id='RECOMMEND'),
                    self.button(bracket_label('SKLADBA / INTERPRET'), styled=True, art_id='MUSIC', kind='prompt'),
                    self.folder(menu_label('POSLOUCHAT ZNOVU', 'limegreen'), 'recent', styled=True),
                    self.folder(menu_label('OBLÍBENÉ SKLADBY', 'limegreen'), 'likes', styled=True),
                    # Nemazat: vyhledávání livestreamů funguje, ale Kodi při přehrání hlásí nedostupné video.
                    # self.folder(menu_label('HUDEBNÍ LIVESTREAM', 'limegreen'), 'livestream', styled=True),
                    self.folder(menu_label('HUDEBNÍ ŽEBŘÍČKY', 'orange'), 'charts', styled=True),
                ]
                self.add_widget_refresh(rows[1:2], target='tips')
            elif kind == 'recommended':
                all_tips = self.folder(play_label('· VŠECHNY TIPY ·', color='red'),
                                       'all_tips', styled=True, art_id='RECOMMEND')
                rows.append(self.add_play_actions(all_tips, self.tip_actions(context=True)))
                for video_id, title in self.recommendation_seeds(self.state(selected)):
                    row = self.folder(play_label(title), 'generated', videoId=video_id,
                                      styled=True, art_id='PLAYLIST', cover_id=video_id)
                    rows.append(self.add_play_actions(
                        row, ((localizedString(60208), {'kind': 'generated', 'videoId': video_id}),)))
                    self.add_widget_refresh([row], target='mix', videoId=video_id)
                self.add_widget_refresh(rows[:1], target='tips')
            elif kind in ('all_tips', 'titles', 'generated'):
                if kind == 'generated':
                    tracks = self.discovery_tracks('quick', videoId, selected)
                    actions = ((localizedString(49965), {'kind': 'generated', 'videoId': videoId}),)
                else:
                    tracks = self.recommendation_tracks(selected)
                    actions = self.tip_actions()
                if tracks:
                    rows.extend(self.button(label, **params) for label, params in actions)
                    rows.extend(self.songs(tracks, backend=selected))
                elif kind != 'generated':
                    rows.append(self.folder(localizedString(49963), 'last'))
                else:
                    show_notification(localizedString(49985))
                if kind == 'generated':
                    self.add_widget_refresh(rows, target='mix', videoId=videoId)
                else:
                    self.add_widget_refresh(rows, target='tips')
            elif kind in ('charts', 'videos'):
                for label, identifier in YOUTUBE_MUSIC_CHARTS:
                    title = localizedString(label)
                    item = self.menu_item(menu_label(title), 'PLAYLIST')
                    item.addContextMenuItems(_sf_cm_items([
                        (localizedString(60209), self.shuffle_playlist_command(identifier)),
                        download_audio_menu(self.plugin.url, playlistId=identifier, title=title)]))
                    rows.append((self.url('playlist', playlistId=identifier, music='true'), item, True))
                rows.append(self.chart_search_folder('new_music_video'))
                if kind == 'charts':
                    rows.extend(self.chart_search_folder('chart_search', shelf=index)
                                for index in range(len(CHART_SEARCHES)))
            elif kind in ('chart_search', 'new_music_video', 'livestream'):
                if kind == 'livestream':
                    query = {'q': 'Music', 'type': 'video', 'features': 'live'}
                else:
                    target = self.chart_target(kind, shelf)
                    if target is None:
                        return False
                    query = {'q': target[1], 'type': 'playlist'}
                results = self.client.search(query, raw=True, expected_profile=selected.request_token)
                if results is None or read_backend() != selected:
                    return False
                rows.extend(self.topic_cards(results))
                if not rows:
                    show_notification(localizedString(49985))
            elif kind in ('quick', 'last', 'recent', 'likes'):
                if kind == 'last':
                    history, _, _ = self.client.watch_history(page=1, expected_profile=selected.request_token)
                    if read_backend() != selected:
                        return False
                    videoId = history[0]['videoId'] if history else ''
                    kind = 'quick'
                tracks = self.discovery_tracks(kind, videoId, selected)
                if read_backend() != selected:
                    return False
                if tracks:
                    rows.append(self.button(localizedString(49965), kind=kind, videoId=videoId))
                    rows.extend(self.songs(tracks, backend=selected))
                elif kind == 'recent':
                    rows.append(self.folder(bracket_label('PROHLEDÁVAT HUDBU', 'orange'), 'search', styled=True, art_id='SEARCH'))
                    show_notification(localizedString(50002))
                else:
                    show_notification(localizedString(49985))
            elif kind == 'topic':
                data = self.client.serverTopic('music', expected_profile=selected.request_token)
                if read_backend() != selected or data is None:
                    return False
                self._check_response(data, 'shelves')
                entry = data.get('shelves', [])[int(shelf)]
                rows.extend(self.topic_cards(entry.get('items'), seen=FEATURED_IDS.copy()))
            elif kind == 'search':
                q = (q or xbmcgui.Dialog().input(localizedString(49961))).strip()
                if read_backend() != selected or not q:
                    return False
                data = self.client.serverMusic('search', {'q': q}, expected_profile=selected.request_token)
                if read_backend() != selected:
                    return False
                if data is None:
                    show_notification(localizedString(49994), is_error=True)
                    return False
                self._check_response(data, 'songs')
                for section, default_kind in (('artists', 'artist'), ('albums', 'album')):
                    entries = data.get(section)
                    for entry in entries if isinstance(entries, list) else ():
                        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id']:
                            continue
                        title = entry.get('title')
                        title = title if isinstance(title, str) and title else entry['id']
                        label = search_folder_label(title, channel=default_kind == 'artist')
                        rows.append(self.folder(label, default_kind, styled=True, id=entry['id']))
                playlists = self.optional(lambda: self.client.search(
                    {'q': q, 'type': 'playlist'}, raw=True, notify=False,
                    expected_profile=selected.request_token), [])
                if read_backend() != selected:
                    return False
                rows.extend(self.topic_cards(playlists))
                tracks = music_tracks(data['songs'])
                rows.extend(self.songs(tracks, backend=selected, uppercase=False))
                if not rows:
                    show_notification(localizedString(49985))
            elif kind in ('mix', 'album', 'artist'):
                params = {'id': id} if kind != 'mix' else {'list': playlist_id, 'v': videoId}
                data = self.client.serverMusic(kind, params, expected_profile=selected.request_token)
                if read_backend() != selected or data is None:
                    return False
                fields = ('songs', 'shelves') if kind == 'artist' else ('songs',)
                self._check_response(data, *fields)
                if data.get('songs'):
                    rows.append(self.button(localizedString(49965), kind=kind, id=id, list=playlist_id, videoId=videoId))
                if kind == 'artist' and data.get('radioId'):
                    rows.append(self.folder(localizedString(49962), 'mix', list=data['radioId']))
                rows.extend(self.songs(data.get('songs', []), backend=selected))
                for entry in data.get('shelves', []):
                    for card in entry.get('items', []):
                        if card.get('kind') in ('album', 'artist'):
                            rows.append(self.folder(card.get('title') or card['id'], card['kind'], id=card['id']))
            if read_backend() != selected:
                xbmc.log(f'[TUBE.ER music] {safe_kind}: server profile changed', xbmc.LOGWARNING)
                return False
            return self.plugin.addDirectory(
                sorted(rows, key=lambda row: not row[2]) if kind != 'home' else rows,
                music_kind=kind, q=q)
        except Exception as error:
            if read_backend() != selected:
                xbmc.log(f'[TUBE.ER music] {safe_kind}: server profile changed', xbmc.LOGWARNING)
                return False
            xbmc.log(f'[TUBE.ER music] {safe_kind}: {type(error).__name__}', xbmc.LOGWARNING)
            show_notification(localizedString(49998), is_error=True)
            return False

    def shuffle_playlist_command(self, identifier):
        return f"RunPlugin({self.url('play_playlist', playlistId=identifier, shuffle='true')})"

    @staticmethod
    def chart_target(kind, shelf):
        if kind == 'new_music_video':
            return 'NAJÍT ŽEBŘÍČKY  :  NEW MUSIC', NEW_MUSIC_VIDEO_QUERY
        try:
            index = int(shelf)
        except (TypeError, ValueError):
            return None
        if 0 <= index < len(CHART_SEARCHES):
            region, query = CHART_SEARCHES[index]
            return f'NAJÍT ŽEBŘÍČKY  :  {region}', query
        return None

    def chart_search_folder(self, kind, **params):
        title, _ = self.chart_target(kind, params.get('shelf'))
        return self.add_play_actions(self.folder(title, kind, **params),
                                     ((localizedString(60209), {'kind': kind, **params}),))

    def shuffle_chart_search(self, backend, *, title, query):
        results = self.client.search({'q': query, 'type': 'playlist'}, raw=True,
                                     expected_profile=backend.request_token)
        if read_backend() != backend:
            return False
        playlists = [row for row in (results or ()) if row.get('type') == 'playlist' and row.get('playlistId')]
        if not playlists:
            show_notification(localizedString(49985))
            return False
        labels = _sf_cm_labels([row.get('title') or row['playlistId'] for row in playlists])
        index = xbmcgui.Dialog().select(title, labels)
        if not 0 <= index < len(playlists) or read_backend() != backend:
            return False
        xbmc.executebuiltin(self.shuffle_playlist_command(playlists[index]['playlistId']))
        return True

    def play(self, videoId='', kind='mix', id='', list='', **kwargs):
        selected = read_backend()
        if selected.kind != 'tubehaus':
            return False
        try:
            if kind in ('chart_search', 'new_music_video'):
                target = self.chart_target(kind, kwargs.get('shelf'))
                if target is None:
                    return False
                title, query = target
                return self.shuffle_chart_search(selected, title=title, query=query)
            if kind in ('all_tips', 'titles', 'generated'):
                mode = kwargs.get('mode')
                tracks = (self.discovery_tracks('quick', videoId, selected) if kind == 'generated'
                          else self.recommendation_tracks(selected, include_mixes=mode in ('expanded', 'expanded_shuffle')))
                if read_backend() != selected:
                    return False
                if not tracks:
                    show_notification(localizedString(49985))
                    return False
                if mode in ('shuffle', 'expanded_shuffle'):
                    shuffle(tracks)
                return self.play_tracks(tracks, selected)
            if kind in ('quick', 'recent', 'likes'):
                tracks = self.discovery_tracks(kind, videoId, selected)
                if read_backend() != selected:
                    return False
                if not tracks:
                    show_notification(localizedString(49985))
                    return False
                return self.play_tracks(tracks, selected, radio=kind == 'quick')
            if not list and not id:
                if not videoId:
                    player = xbmc.Player() if kind != 'prompt' else None
                    if player is not None and player.isPlayingVideo():
                        videoId = player.getVideoInfoTag().getUniqueID('tubeer.video')
                    # TUBEHAUS :: The menu accepts a song/artist query, not an arbitrary video ID.
                    # videoId = videoId or xbmcgui.Dialog().input(localizedString(49948))
                    if not videoId:
                        query = xbmcgui.Dialog().input(localizedString(49962)).strip()
                        if read_backend() != selected or not query:
                            return False
                        found = self.client.serverMusic('search', {'q': query}, expected_profile=selected.request_token)
                        if read_backend() != selected or found is None:
                            return False
                        self._check_response(found, 'songs')
                        songs = [song for song in found.get('songs', [])
                                 if isinstance(song, dict) and re.fullmatch(r'[A-Za-z0-9_-]{11}', str(song.get('id') or ''))]
                        if not songs:
                            show_notification(localizedString(49966), is_error=True)
                            return False
                        labels = _sf_cm_labels([(song.get('title') or song['id'])
                                  + (' — ' + song['artist'] if song.get('artist') else '') for song in songs])
                        index = xbmcgui.Dialog().select(localizedString(49962), labels)
                        if read_backend() != selected or index < 0 or index >= len(songs):
                            return False
                        videoId = songs[index]['id']
                if not videoId:
                    return False
                list = 'RDAMVM' + videoId
            if kind == 'prompt':
                kind = 'mix'
            params = {'id': id} if kind in ('album', 'artist') else {'list': list, 'v': videoId}
            if read_backend() != selected:
                return False
            data = self.client.serverMusic(kind, params, expected_profile=selected.request_token)
            if read_backend() != selected or data is None:
                return False
            self._check_response(data, 'songs')
            tracks = music_tracks(data.get('songs'))
            if not tracks:
                show_notification(localizedString(49966), is_error=True)
                return False
            return self.play_tracks(tracks, selected, radio=kind == 'mix')
        except Exception:
            if read_backend() != selected:
                return False
            raise
