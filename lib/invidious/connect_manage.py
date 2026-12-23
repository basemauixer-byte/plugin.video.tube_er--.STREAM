"""Remote music menus. Listing a directory must never silently change a library."""

from urllib.parse import urlencode

import xbmcgui
from iapc import Client
from nuttig import localizedString as label

from .backend import read_backend
from .connect_display import manage_path, song_label
from .connect_menu import menu_label, playlist_label
from .connect_pages import LIBRARY_SIZE
from .connect_store import song_data
from .connect_ui import browse, playlist_cover, rows, tracks


def manage(url, params, options, *, direct=False):
    selected = read_backend()
    op = params.get('op')
    if selected.kind != 'tubehaus' or params.get('ns') != selected.namespace:
        return []
    if op == 'pick':
        return browse(url, manage=True, **options)
    client = Client().instance
    out = []

    def folder(caption, operation, info=None, **extra):
        li = xbmcgui.ListItem(menu_label(caption), offscreen=True)
        li.setArt({'thumb': playlist_cover(info or {})})
        out.append((manage_path(url, selected, operation, **extra), li, True))

    row = {}
    if op != 'copy':
        try:
            row = song_data(params)
        except (ValueError, TypeError, OverflowError):
            return []
        row.pop('art')
    if op == 'video_music':
        # Only fetch details when the user explicitly opens the video menu.
        info = client.rawVideo(row['id'], expected_profile=selected.request_token)
        if read_backend() != selected:
            return []
        info = info if isinstance(info, dict) else {}
        title = str(info.get('title') or row['title'])[:300]
        artist = str(info.get('author') or row['artist'])[:200]
        music = info.get('music') or info.get('musicTracks')
        songs, searches = [], []
        for m in music[:100] if isinstance(music, list) else ():
            if not isinstance(m, dict):
                continue
            name = str(m.get('song') or m.get('title') or '').strip()
            if not name:
                continue
            match = tracks([dict(m, title=name)])
            if match:
                songs.extend(match)
            else:
                searches.append((name + ' ' + str(m.get('artist') or '')).strip()[:200])
        if not songs and not searches and title != row['id']:
            result = client.serverMusic('song', {'v': row['id'], 'title': title, 'artist': artist,
                                        'len': str(info.get('lengthSeconds') or 0)}, quiet=True,
                                        expected_profile=selected.request_token)
            if read_backend() != selected:
                return []
            songs = tracks([result.get('song')]) if isinstance(result, dict) else []
            if not songs:
                searches.append((title + ' ' + artist).strip()[:200])
        if songs:
            out.extend(rows(url, songs, context=True))
        for query in dict.fromkeys(searches):
            path = url + '?' + urlencode({'action': 'connect_music', 'kind': 'search', 'q': query})
            out.append((path, xbmcgui.ListItem(menu_label(label(56287) + ' · ' + query), offscreen=True), True))
    elif op == 'track':
        state = client.serverMusic('state', expected_profile=selected.request_token) or {}
        liked = any(isinstance(v, dict) and v.get('id') == row['id'] for v in state.get('likes') or [])
        # The server owns eviction. Fetch its capacity only in the save dialog,
        # never during a feed listing or on each track in a queue.
        caption = label(56259 if liked else 56258)
        try:
            health = client.downloadCapabilities(expected_profile=selected.request_token)
        except Exception:  # Older servers may not expose health to this session.
            health = None
        limit = health.get('music_likes_max') if isinstance(health, dict) else None
        if type(limit) is int and limit > 0 and isinstance(state.get('likes'), list):
            caption += f" · {len(state['likes'])} / {limit}"
        folder(caption, 'unlike' if liked else 'like', **row)
        folder(label(56260), 'new', **row)
        folder(label(56262), 'dest', **row)
    elif op == 'dest':
        index = str(params.get('index', '0'))
        if not index.isdecimal() or len(index) > 5:
            return []
        start = int(index)
        lists = client.connectLibrary(expected_profile=selected.request_token) or []
        for pl in lists[start : start + LIBRARY_SIZE]:
            if pl['playlistId'].startswith('HP'):
                title = pl.get('title') or pl['playlistId']
                folder(playlist_label(title), 'add', info=pl, destination=pl['playlistId'], name=title, **row)
        if start + LIBRARY_SIZE < len(lists):
            folder(label(56268), 'dest', index=start + LIBRARY_SIZE, **row)
        if not out:
            folder(label(56260), 'new', **row)
    elif op in ('like', 'unlike', 'new', 'add', 'copy'):
        if selected != read_backend():
            return []
        dialog = xbmcgui.Dialog()
        title = params.get('name', '')[:150]
        if op in ('new', 'copy'):
            title = dialog.input(
                label(56260 if op == 'new' else 56261), defaultt=title or row.get('title', '')
            ).strip()
            approved = bool(title)
        else:
            heading = label({'like': 56258, 'unlike': 56259, 'add': 56262}[op])
            approved = dialog.yesno(heading, song_label(row) + ('\n' + playlist_label(title) if op == 'add' else ''))
        status = 56269
        if approved and read_backend() == selected:
            ok = client.connectSave(
                op,
                row,
                destination=params.get('destination', ''),
                name=title,
                source=params.get('source', ''),
                expected_profile=selected.request_token,
            )
            status = (56270 if op == 'unlike' else 56263) if ok else 56264
        if read_backend() == selected:
            dialog.notification('TUBE.ER', label(status))
            if direct:
                if status == 56270:
                    import xbmc
                    xbmc.executebuiltin('Container.Refresh')
                return []
            target = 'likes' if op in ('like', 'unlike') else 'library'
            out.append(
                (
                    url + '?action=connect_music&kind=' + target,
                    xbmcgui.ListItem(label(status), offscreen=True),
                    True,
                )
            )
    return out if read_backend() == selected else []
