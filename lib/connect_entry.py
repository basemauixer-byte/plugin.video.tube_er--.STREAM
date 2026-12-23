"""Avoid loading video playback code for a music directory request."""
from sys import argv
from urllib.parse import parse_qsl


def jump_to_song(params):
    """Select an absolute position in the existing audio queue, without reopening it."""
    import json
    from urllib.parse import urlsplit

    import xbmc

    try:
        # Kodi's playlistposition starts at zero. CurrentItem starts at one.
        raw = params.get('position')
        index = int(raw) if raw else int(params.get('number', '0')) - 1
        queue = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        if not 0 <= index < queue.size() or not xbmc.Player().isPlayingAudio():
            return False
        path = queue[index].getPath()  # pyright: ignore[reportIndexIssue]
        media = urlsplit(path)
        if media.scheme not in ('http', 'https') or not media.path.startswith('/tubeer-audio/'):
            return False
        # Reject a stale OSD row if a remote has replaced or reordered the playlist.
        if params.get('file') and media.path.rsplit('/', 1)[-1] != params['file']:
            return False
        response = xbmc.executeJSONRPC(json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GoTo',
            'params': {'playerid': xbmc.PLAYLIST_MUSIC, 'to': index},
        }))
        return json.loads(response).get('result') == 'OK'
    except (IndexError, TypeError, RuntimeError, ValueError):
        return False


def dispatch(url, handle, query, *args):
    params = dict(parse_qsl(query.lstrip('?')))
    if params.get('action') == 'connect_goto':
        # Only an explicit RunPlugin action may move playback. Browsing is read-only.
        return int(handle) < 0 and jump_to_song(params)
    if params.get('action') == 'connect_queue':
        import xbmc
        import xbmcplugin
        from time import monotonic
        from invidious.connect_queue import queue_rows

        handle = int(handle)
        if handle < 0:
            return False
        success = False
        started = monotonic()
        try:
            result = queue_rows(url, params.get('tracks', ''), params.get('offset', '0'),
                                params.get('warm', ''))
            xbmcplugin.setContent(handle, 'songs')
            if result:
                success = bool(xbmcplugin.addDirectoryItems(handle, result, len(result)))
                if success:
                    xbmc.log(f'TUBE.ER Connect Chrome queue: {len(result)} tracks, '
                             f'{round((monotonic() - started) * 1000)} ms', xbmc.LOGDEBUG)
            return success
        finally:
            xbmcplugin.endOfDirectory(handle, success, False, False)
    if params.get('action') == 'connect_play':
        from invidious.connect_player import play
        return play(url, int(handle), params)
    if not params and url.rstrip('/').endswith('/connect'):
        params['action'] = 'connect_music'
    if params.get('action') not in ('connect_music', 'connect_manage'):
        from plugin import dispatch as dispatch_plugin
        return dispatch_plugin(url, handle, query, *args)

    if params.get('action') == 'connect_manage' and int(handle) < 0:
        if params.get('op') in ('like', 'unlike'):
            from invidious.connect_manage import manage
            manage(url, params, {}, direct=True)
        return

    import xbmcplugin
    from invidious.connect_ui import browse

    handle = int(handle)
    success = False
    try:
        allowed = ('kind', 'id', 'shelf', 'index', 'q', 'route')
        options = {k: params[k] for k in allowed if k in params}
        if params.get('action') == 'connect_manage':
            from invidious.connect_manage import manage
            items = manage(url, params, options)
        else:
            items = browse(url, **options)
        xbmcplugin.setContent(handle, 'songs')
        success = bool(xbmcplugin.addDirectoryItems(handle, items, len(items)))
    finally:
        xbmcplugin.endOfDirectory(handle, success, False, False)


if __name__ == '__main__':
    dispatch(*argv)
