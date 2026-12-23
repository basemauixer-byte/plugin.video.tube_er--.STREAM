"""Plain native music ListItems for JSON-RPC, Kodi and Yatse."""
import re
from random import shuffle
from urllib.parse import urlencode, urlsplit

import xbmcaddon
import xbmcgui

from .backend import read_backend
from .connect_audio import artist_mbids
from .connect_display import (
    favourite_item,
    item,
    manage_path,
    menu_item,
    song_label,
    track_path,
)
from .connect_menu import (
    bracket_label,
    CHART_ART,
    FEATURED,
    YOUTUBE_MUSIC_CHARTS,
    menu_label,
    playlist_label,
)
from .connect_pages import LIBRARY_SIZE

# The common JSON-RPC paths need neither the video UI nor the IAPC HTTP server.
_addon = xbmcaddon.Addon('plugin.video.tube_er')
localizedString = _addon.getLocalizedString
getSetting = _addon.getSetting


def service():
    from iapc import Client
    return Client().instance


ID = re.compile(r'[A-Za-z0-9_-]{11}')


def playlist_cover(data):
    # Never hand out the backend origin, query params or account information.
    for key in ('playlistThumbnail', 'thumb', 'thumbnail'):
        raw = data.get(key)
        if not isinstance(raw, str):
            continue
        try:
            match = re.search(r'/vi/([A-Za-z0-9_-]{11})/', urlsplit(raw).path)
        except ValueError:
            continue
        if match:
            return f'https://i.ytimg.com/vi/{match[1]}/hqdefault.jpg'
    return 'special://home/addons/plugin.video.tube_er/resources/icons/MAIN--PLAYLIST.webp'


def tracks(values):
    result = []
    for value in values if isinstance(values, list) else []:
        if isinstance(value, str):
            value = {'id': value}
        if not isinstance(value, dict):
            continue
        identifier = value.get('id') or value.get('videoId')
        if not isinstance(identifier, str) or not ID.fullmatch(identifier):
            continue
        try:
            duration = max(0, min(86400, int(value.get('len') or value.get('lengthSeconds') or 0)))
        except (TypeError, ValueError, OverflowError):
            duration = 0
        result.append({'id': identifier, 'title': str(value.get('title') or identifier)[:300],
                       'artist': str(value.get('artist') or value.get('author') or '')[:200], 'len': duration,
                       'musicbrainzartistid': artist_mbids(value),
                       'artistId': str(value.get('artistId') or value.get('authorId') or '')[:100],
                       'albumArtist': str(value.get('albumArtist') or '')[:200],
                       'year': str(value.get('year') or '')[:4],
                       'genre': str(value.get('genre') or '')[:100],
                       'album': str(value.get('album') or '')[:300],
                       'description': str(value.get('description') or '')[:800]})
    return result


def rows(plugin_url, songs, offset=0, *, remote=True, local=False, alternate=False, context=False, prepared=None, liked=False, actions=(), via_loopback=False):
    selected = read_backend()
    urls = [] if via_loopback else (prepared or [])
    if not urls and remote and songs:
        extra = {'via_loopback': True} if via_loopback else {}
        if xbmcgui.Window(10000).getProperty('tubeer.connect.tags') == '1':
            extra['songs'] = songs
        urls = service().connectURLs([s['id'] for s in songs], offset, local, alternate,
                                     expected_profile=selected.request_token, **extra)
    if read_backend() != selected or ((local or alternate) and len(urls or []) != len(songs)):
        return []
    result = []
    context_label = favourite_label = ''
    if context:
        # Match the other TUBE.ER menus. Format each caption once per page.
        from nuttig.sf_context_style import label as context_style
        context_label = context_style(localizedString(56257))
        favourite_label = context_style(localizedString(56259 if liked else 56258))
    for i, song in enumerate(songs):
        if len(urls or []) == len(songs):
            path = urls[i]
        else:
            # Kodi sorts the directory by filename before adding to Playlist 0.
            path = plugin_url + '?' + urlencode({'ord': f'{offset+i:05d}', 'action': 'connect_audio',
                'videoId': song['id'], 'title': song['title'], 'artist': song['artist'], 'len': song['len']})
        li = item(song, path, playback=local or not context)
        if context:
            if plugin_url.rstrip('/') == 'plugin://plugin.video.tube_er' and path.startswith(('http://','https://')):
                # Kodi's Files.GetDirectory(media=video) otherwise does a remote
                # stat and video-library lookup per M4A. Only the directory row
                # needs a second tag. Resolved and queued items stay audio-only.
                video = li.getVideoInfoTag()
                video.setTitle(song['title'])
                video.setArtists([song['artist']] if song.get('artist') else [])
                video.setDuration(song['len'])
                if song.get('album'):
                    video.setAlbum(song['album'])
                if song.get('track'):
                    video.setTrackNumber(song['track'])
            li.addContextMenuItems([
                favourite_item(plugin_url, selected, song, favourite_label, liked),
                menu_item(plugin_url, selected, song, context_label),
                *actions,
            ])
        result.append((path, li, False))
    return result


def browse(plugin_url, kind='home', id='', shelf='0', index='0', q='', route='', manage=False, collect=None):
    selected = read_backend()
    if selected.kind != 'tubehaus':
        return []
    try:
        start = max(0, int(index))
    except (ValueError, TypeError):
        return []
    if start > (99000 if kind == 'likes' else 10000):
        return []
    # Read once so the cursor and slice agree even if the setting changes mid-request.
    if collect is None:
        from .connect_pages import track_page_size
        page_size = track_page_size(getSetting('connect.page.size'))
    else:
        page_size = 100  # Full playback always follows the source page size.
    cached = None
    if not manage and collect is None and (kind in ('likes', 'recent', 'library', 'mine', 'opened', 'searches', 'recommended')
                                            or (kind == 'quick' and not id)):
        from .connect_fast import read_page
        cached = read_page('@' + kind, start, route == 'alternate', selected, page_size)
    client = collect or (None if cached or kind in ('home', 'feed', 'charts', 'featured', 'playlist') else service())
    out = []
    def playback_menu(source, options):
        from nuttig.sf_context_style import label as style
        result = []
        for number, suffix in ((56284, '_all'), (56285, '_shuffle')):
            args = {'action': 'connect_play', 'kind': source + suffix, 'route': route}
            args.update({k: options[k] for k in ('id', 'q', 'shelf') if k in options})
            command = plugin_url + '?' + urlencode(args)
            result.append((style(localizedString(number)), f'RunPlugin("{command}")'))
        return result

    def folder(label, *, info=None, path=None, next_tracks=False, **params):
        path = path or plugin_url + '?' + urlencode({'action':'connect_music', 'route': route, **params})
        if params.get('kind') == 'playlist':
            label = playlist_label(str(label))
        # Mark direct TubeHaus /feed/music links, not arbitrary playlist IDs.
        target = params.get('kind')
        music = (
            kind == 'feed'
            or (kind == 'home' and target in ('search', 'likes', 'recent', 'feed', 'charts', 'featured'))
            or (kind in ('recommended', 'featured', 'charts', 'mine') and target == 'playlist')
            or (kind == 'opened' and target in ('artist', 'album'))
            or (kind == 'searches' and bool(params.get('q')))
            or (kind == 'topics' and target == 'shelf')
        )
        if kind == 'home' and target == 'search':
            text = bracket_label('VYHLEDAT HUDBU', 'orange')
        else:
            text = menu_label(str(label), music=music)
        if next_tracks:
            text = f'[B][COLOR orange]|] ••• {label} •••• ►[/COLOR][/B]'
        li = xbmcgui.ListItem(text, offscreen=True)
        if plugin_url.rstrip('/') == 'plugin://plugin.video.tube_er':
            li.getVideoInfoTag().setTitle(str(label))
        cover = ('special://home/addons/plugin.video.tube_er/resources/icons/ADDON--NEXT.webp'
                 if next_tracks else playlist_cover(info or {}))
        li.setArt({'thumb': cover, 'icon': cover, 'poster': cover, 'fanart': ''})
        if info and info.get('videoCount') is not None:
            li.setLabel2('♫ ' + str(info['videoCount']))
        if not manage and not next_tracks and (
            target in ('playlist', 'recent', 'likes', 'quick', 'album', 'artist', 'mix')
            or (target == 'search' and params.get('q') and kind == 'searches')
        ):
            li.addContextMenuItems(playback_menu(target, params))
        if kind == 'home' and target == 'feed' and not manage:
            from nuttig.sf_context_style import label as style
            command = plugin_url + '?' + urlencode({'action': 'connect_play', 'kind': 'handoff',
                                                      'route': route, 'ns': selected.namespace})
            li.addContextMenuItems([(style(localizedString(56271)), f'RunPlugin("{command}")')])
        out.append((path, li, True))
    def play_item(label, suffix, **params):
        path = plugin_url + '?' + urlencode({'action': 'connect_play', 'route': route,
                                             'kind': kind + suffix, **params})
        li = xbmcgui.ListItem(menu_label(label), path=path, offscreen=True)
        li.setArt({'thumb': playlist_cover({}), 'icon': playlist_cover({})})
        li.setProperty('playlist_type_hint', '0')
        li.setProperty('IsPlayable', 'true')
        li.setProperty('ForceResolvePlugin', 'true')
        li.setProperty('OverrideInfotag', 'true')
        li.setMimeType('audio/mp4')
        li.setContentLookup(False)
        tag = li.getMusicInfoTag()
        tag.setMediaType('song')
        tag.setTitle(label)
        tag.setURL(path)
        out.append((path, li, False))

    mode = ''
    for suffix in ('_all', '_shuffle'):
        if kind.endswith(suffix) and kind[:-len(suffix)] in ('playlist', 'search', 'likes', 'recent', 'shelf', 'artist', 'album', 'mix', 'quick'):
            kind, mode = kind[:-len(suffix)], suffix
            start = 0
            break

    def song_list(songs, *, title='', total=None, folders=(), prepared=None, **params):
        if not songs:
            return []
        if mode:
            # Shuffle before creating numbered audio URLs so file sorting in Kodi
            # preserves the chosen order across all batches.
            if mode == '_shuffle':
                shuffle(songs)
            visible = songs
        else:
            visible = songs[start:start + page_size] if total is None else songs
            if not visible:
                return []
            if manage:
                if kind == 'playlist':
                    folder(localizedString(56261), path=manage_path(plugin_url, selected, 'copy',
                           source=id, name=str(title or id)[:150]))
                for song in visible:
                    folder(song_label(song), info={'thumb': f"/vi/{song['id']}/"},
                           path=track_path(plugin_url, selected, song))
                return out if read_backend() == selected else []
            # play_item(localizedString(56256), '_all', **params)
            # Yatse provides shuffle in its Play menu. Keep the saved action available.
            # play_item(localizedString(56255), '_shuffle', **params)

        if title and kind == 'playlist':
            title = playlist_label(str(title))
        for number, song in enumerate(visible, start + 1):
            song['track'] = number
            if title:
                song['playlist'] = str(title)[:300]
        if collect is not None:
            return visible if mode and read_backend() == selected else []
        actions = playback_menu(kind, params) if not mode else ()
        for offset in range(0, len(visible), 100):
            if read_backend() != selected:
                return []
            batch = visible[offset:offset + 100]
            items = rows(plugin_url, batch, start + offset, alternate=route == 'alternate', context=not mode,
                         prepared=prepared if not mode else None, liked=kind == 'likes', actions=actions,
                         via_loopback=route == 'kodi')
            if len(items) != len(batch):
                return []
            out.extend(items)
        if not mode:
            # folder(localizedString(56257), path=manage_path(plugin_url, selected, 'pick',
                   # kind=kind, index=start, route=route, **params))
            for entry in folders:
                related(entry)
        end = start + (page_size if total is not None else len(visible))
        if not mode and end < (len(songs) if total is None else total):
            folder(localizedString(56249), next_tracks=True, kind=kind, index=end, **params)
        return out if read_backend() == selected else []

    def related(entry):
        if entry.get('playlistId'):
            folder(entry.get('title') or entry['playlistId'], info=entry, kind='playlist', id=entry['playlistId'])
        elif entry.get('kind') in ('artist', 'album') and entry.get('id'):
            prefix = localizedString(56266 if entry['kind'] == 'artist' else 56267)
            folder(prefix + ' · ' + (entry.get('title') or entry['id']), kind=entry['kind'], id=entry['id'], info=entry)

    def topic(data):
        return data.get('shelves', []) if isinstance(data, dict) else []
    if kind == 'home':
        if not route and _addon.getSettingBool('connect.gateway.enabled') and getSetting('connect.gateway.alternate').strip():
            primary_https = urlsplit(getSetting('connect.gateway.url').strip()).scheme == 'https'
            folder(localizedString(56251 if primary_https else 56252), kind='home', route='primary')
            folder(localizedString(56252 if primary_https else 56251), kind='home', route='alternate')
            return out
        folder(localizedString(56254), kind='search')
        folder(localizedString(56244), kind='library')
        folder(localizedString(56245), kind='likes')
        folder(localizedString(56246), kind='recent')
        folder(localizedString(56247), kind='feed')
        folder(localizedString(56248), kind='charts')
        folder(localizedString(56265), kind='featured')
    elif kind == 'feed':
        from .connect_feed import SECTIONS
        for label, section in SECTIONS:
            folder(localizedString(label), kind=section)
    elif kind == 'quick':
        from .connect_feed import quick_picks
        if cached is not None:
            seed, songs = cached['seed'], tracks(cached['videos'])
        else:
            seed, songs = quick_picks(client, selected.request_token, id)
        if songs:
            return song_list(songs, id=seed, title=localizedString(56274),
                             prepared=cached.get('_connect_urls') if cached else None)
        if not mode and not manage:
            folder(localizedString(56281 if not seed else 56282), kind='search')
    elif kind in ('opened', 'searches', 'recommended', 'featured'):
        if kind != 'featured':
            from .connect_feed import cards
            entries = cached['videos'] if cached is not None else cards(client, selected.request_token, kind)
            for entry in entries:
                if kind == 'searches':
                    folder(entry['q'], kind='search', q=entry['q'])
                else:
                    related(entry)
            if not entries and kind in ('opened', 'searches'):
                folder(localizedString(56283 if kind == 'opened' else 56254), kind='search')
        for name, identifier in FEATURED if kind in ('featured', 'recommended') else ():
            folder(name, kind='playlist', id=identifier)
    elif kind == 'charts':
        for label, identifier in YOUTUBE_MUSIC_CHARTS:
            folder(localizedString(label), kind='playlist', id=identifier, info={'thumb': CHART_ART[identifier]})
    elif kind == 'playlist':
        songs = []
        expected_total = None
        cursor = start
        while True:
            if read_backend() != selected:
                return []
            data = None
            if not mode and not manage:
                from .connect_fast import read_page
                data = read_page(id, cursor, route == 'alternate', selected, page_size)
            if data is None:
                client = client or service()
                # An explicit 100-track directory page still needs lookahead and URLs.
                options = {'playback': True} if mode else ({'browse_page': True} if page_size == 100 else {})
                data = client.connectPlaylist(id, cursor, 100 if mode else page_size,
                                              alternate=route == 'alternate',
                                              expected_profile=selected.request_token, **options) or {}
            videos = data.get('videos') or []
            if not videos:
                return []
            try:
                total = int(data.get('videoCount') or 0)
            except (TypeError, ValueError):
                total = 0
            batch = tracks(videos)
            if not mode:
                prepared = data.get('_connect_urls') if not manage else None
                if prepared:
                    setting = 'connect.gateway.alternate' if route == 'alternate' else 'connect.gateway.url'
                    origin = getSetting(setting).strip().rstrip('/')
                    if (not origin or not isinstance(prepared, list) or len(prepared) != len(batch)
                            or any(not isinstance(path, str) or not path.startswith(origin + '/tubeer-audio/')
                                   or not path.endswith('/' + song['id'] + '.m4a')
                                   for path, song in zip(prepared, batch))):
                        prepared = None
                return song_list(batch, title=data.get('title') or '', total=total, id=id, prepared=prepared)
            if expected_total is not None and total != expected_total:
                return []
            expected_total = total
            cursor += len(videos)
            if not 0 < total <= 10000 or cursor > total or len(batch) != len(videos):
                return []
            songs.extend(batch)
            if cursor == total:
                return song_list(songs, title=data.get('title') or '')
    elif kind in ('library', 'mine'):
        from .connect_feed import library_page
        if cached is None:
            if client is None:
                return []
            cached = library_page(client, selected.request_token, kind, start)
        for pl in cached['videos']:
            folder(pl.get('title') or pl['playlistId'], info=pl, kind='playlist', id=pl['playlistId'])
        end = start + LIBRARY_SIZE
        total = cached['videoCount']
        if end < total:
            folder(f'▶ {end + 1}–{min(end + LIBRARY_SIZE, total)} / {total}', kind=kind, index=end)
    elif cached is not None and kind in ('likes', 'recent'):
        return song_list(tracks(cached['videos']), total=cached['videoCount'], prepared=cached.get('_connect_urls'))
    elif client is None:
        return []
    elif kind in ('album', 'artist', 'mix') and id:
        params = {'id': id} if kind != 'mix' else {'v': id, 'list': 'RDAMVM' + id}
        data = client.serverMusic(kind, params, expected_profile=selected.request_token) or {}
        cards = [v for section in topic(data) for v in section.get('items') or [] if isinstance(v, dict)]
        songs = tracks(data.get('songs'))
        if songs:
            return song_list(songs, id=id, title=data.get('title') or '', folders=cards if not start else ())
        if not mode and not manage:
            for entry in cards:
                related(entry)
    elif kind == 'search':
        # Kodi's input request can be answered from the Yatse remote keyboard.
        query = (q or xbmcgui.Dialog().input(localizedString(56254)) or '').strip()[:200]
        if not query or read_backend() != selected:
            return []
        data = client.serverMusic('search', {'q': query}, expected_profile=selected.request_token)
        if read_backend() != selected:
            return []
        if not isinstance(data, dict) or not isinstance(data.get('songs'), list):
            folder(localizedString(49994), kind='search', q=query)
            return out
        unique = {}
        for song in tracks(data['songs']):
            unique.setdefault(song['id'], song)
        songs = list(unique.values())
        cards = [dict(v, kind=section[:-1]) for section in ('artists', 'albums')
                 for v in data.get(section) or [] if isinstance(v, dict) and v.get('id')] if not start else []
        if not songs and cards and not mode and not manage:
            for entry in cards:
                related(entry)
        elif start >= len(songs):
            folder(localizedString(49985), kind='search')
        else:
            return song_list(songs, q=query, folders=cards)
    elif kind in ('likes', 'recent'):
        data = client.serverMusic('state', expected_profile=selected.request_token) or {}
        return song_list(tracks(data.get(kind)))
    elif kind in ('topics', 'shelf'):
        data = client.serverTopic('music', expected_profile=selected.request_token)
        shelves = topic(data)
        if kind == 'topics':
            for i, entry in enumerate(shelves):
                folder(entry.get('title') or f'Music {i+1}', kind='shelf', shelf=i)
        elif str(shelf).isdigit() and 0 <= int(shelf) < len(shelves):
            entries = [v for v in shelves[int(shelf)].get('items') or [] if isinstance(v, dict)]
            folders = [v for v in entries if v.get('playlistId')] if not start else []
            songs = tracks([v for v in entries if not v.get('playlistId')])
            if songs:
                return song_list(songs, shelf=shelf, folders=folders)
            for entry in folders:
                folder(entry.get('title') or entry['playlistId'], info=entry, kind='playlist', id=entry['playlistId'])
    return out if read_backend() == selected else []
