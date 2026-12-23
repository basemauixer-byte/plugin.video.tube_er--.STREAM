"""Start a native Kodi music queue from a Connect action or saved shortcut."""
from time import monotonic

import xbmc
import xbmcgui
import xbmcplugin
from iapc import Client

from .backend import read_backend
from .connect_display import item as music_item
from .connect_ui import browse

SOURCES = ('playlist', 'likes', 'recent', 'search', 'shelf', 'album', 'artist', 'mix', 'quick')


def handoff(selected, params):
    from nuttig import localizedString

    if selected.kind != 'tubehaus' or params.get('ns') != selected.namespace:
        return False
    dialog = xbmcgui.Dialog()
    title = localizedString(56271)
    options = {'via_loopback': True} if params.get('route') == 'kodi' else {}
    plan = Client().instance.connectPlan('handoff', alternate=params.get('route') == 'alternate',
                                         expected_profile=selected.request_token, **options)
    if read_backend() != selected:
        return False
    if not plan:
        dialog.ok(title, localizedString(56300))
        return False
    songs, paths, index = plan['songs'], plan['paths'], plan['index']
    if not (len(paths) == len(songs) and 0 <= index < len(paths) and all(paths)):
        return False
    seconds = float(plan['seconds'])
    text = localizedString(56301).format(index + 1, len(paths), int(seconds) // 60, int(seconds) % 60)
    if not dialog.yesno(title, songs[index]['title'] + '\n' + text):
        return False
    entries = [(p, music_item(s, p, playback=True)) for p, s in zip(paths, songs)]
    if read_backend() != selected:
        return False
    player = xbmc.Player()
    queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    queue.clear()
    for path, entry in entries:
        queue.add(path, entry)
    player.play(queue, startpos=index)
    if seconds < 1:
        return True
    monitor = xbmc.Monitor()
    deadline = monotonic() + 15
    while monotonic() < deadline and not monitor.waitForAbort(0.2):
        if read_backend() != selected:
            return False
        if not player.isPlayingAudio() or player.getPlayingFile() != paths[index]:
            continue
        if queue.getposition() != index or queue.size() != len(paths):
            return False
        duration = player.getTotalTime() or songs[index].get('len') or 0
        if player.getTime() < 3 and (not duration or duration > seconds):
            player.seekTime(seconds)
            return True
        if player.getTime() >= 3:
            return True
    return False


def play(url, handle, params):
    selected = read_backend()
    resolved = None
    try:
        source = str(params.get('kind') or 'playlist')
        if source == 'handoff':
            return handle < 0 and handoff(selected, params)
        randomize = str(params.get('shuffle', '')).lower() in ('true', '1', 'yes')
        if source.endswith(('_all', '_shuffle')):
            randomize = source.endswith('_shuffle')
            source = source.rsplit('_', 1)[0]
        identifier = params.get('id') or params.get('playlistId') or ''
        if source not in (*SOURCES, 'resume') or (source in ('playlist', 'album', 'artist', 'mix') and not identifier):
            return False
        mode = source + ('_shuffle' if randomize else '_all')
        if (handle >= 0 or source in SOURCES) and xbmcgui.Window(10000).getProperty('tubeer.connect.plan') == '1':
            query = params.get('q', '')
            if source == 'search' and not query.strip():
                from nuttig import localizedString
                query = xbmcgui.Dialog().input(localizedString(56254))
                if not query.strip():
                    return False
            options = {'via_loopback': True} if params.get('route') == 'kodi' else {}
            started = monotonic()
            plan = Client().instance.connectPlan('resume' if source == 'resume' else mode, identifier,
                    query, params.get('shelf', '0'), params.get('route') == 'alternate',
                    expected_profile=selected.request_token, **options)
            if read_backend() != selected:
                return False
            if plan:
                xbmc.log(f'TUBE.ER Connect queue plan: {round((monotonic() - started) * 1000)} ms', xbmc.LOGDEBUG)
                # The playback observer enriches artist metadata after audio starts.
                first = music_item(plan['song'], plan['path'], playback=True)
                if handle >= 0:
                    resolved = first
                else:
                    queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
                    queue.clear()
                    queue.add(plan['path'], first)
                    xbmc.Player().play(queue)
                return True
            if handle >= 0:
                return False
        if source == 'resume':
            return False
        entries = browse(url, kind=mode, id=identifier, q=params.get('q', ''),
                         shelf=params.get('shelf', '0'), route=params.get('route', ''))
        if not entries or any(folder or not path for path, _, folder in entries):
            return False
        if selected != read_backend():
            return False
        queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        # Player.Open resolves the first entry itself. RunPlugin needs an explicit start.
        if handle < 0:
            queue.clear()
            for path, item, _ in entries:
                queue.add(path, item)
            xbmc.Player().play(queue)
        else:
            for path, item, _ in entries[1:]:
                queue.add(path, item)
            resolved = entries[0][1]
        return True
    finally:
        if handle >= 0:
            xbmcplugin.setResolvedUrl(handle, resolved is not None, resolved or xbmcgui.ListItem(offscreen=True))
