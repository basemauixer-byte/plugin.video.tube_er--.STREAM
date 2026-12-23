"""Reusable Kodi view selection, including Arctic Fuse 3.

Call after endOfDirectory/addDirectory. View IDs belong to the active skin;
0 disables the override. Widgets and multisearch must keep their host view.
Copy this module into another addon's lib directory and import apply_view_mode.
"""
from urllib.parse import parse_qs, urlsplit

import xbmc


_DIRECTORY_SECTIONS = {
    'watch_history': 'history',
    'feed': 'following',
    'channels': 'following',
    'subscriptions': 'following',
    'playlist': 'playlists',
    'playlists': 'playlists',
    'liked_playlist': 'playlists',
    'user_playlists': 'playlists',
    'local_playlists': 'playlists',
    'local_playlist': 'playlists',
    'home_recommendations': 'recommendations',
    'music_recommendations': 'recommendations',
    'channel': 'channel',
}

_MUSIC_SECTIONS = {
    'recent': 'history',
    'likes': 'playlists',
    'recommended': 'recommendations',
    'all_tips': 'recommendations',
    'generated': 'recommendations',
    'album': 'playlists',
    'mix': 'playlists',
    'artist': 'channel',
}


def directory_view_mode(get_setting, action, *, query='', playlist_id='', music_kind=''):
    section = _DIRECTORY_SECTIONS.get(action)
    if action in ('search', 'channel_search') and query:
        section = 'search'
    elif action == 'playlist' and playlist_id == 'wl':
        section = 'watch_later'
    elif action == 'tubehaus_music':
        section = 'search' if music_kind == 'search' and query else _MUSIC_SECTIONS.get(music_kind)

    if section:
        view_id = get_setting(f'view.section.{section}', '0')
        if view_id in ('501', '511', '581', '585'):
            return view_id, True
    if section == 'search':
        view_id = get_setting('view.search_view_id', '0').strip()
        if view_id.isascii() and view_id.isdecimal() and int(view_id) > 0:
            return view_id, True
    return get_setting('view.force_view_id', '0'), False


def apply_view_mode(view_id, *, video_list=True, widgets=False, multisearch=False,
                    plugin_url='', match_query=False):
    """Queue Container.SetViewMode without blocking the plugin for a fixed delay."""
    text = str(view_id or '').strip()
    if not text.isdecimal() or not text.isascii() or int(text) <= 0:
        return False
    if widgets or multisearch or not video_list:
        return False
    if not xbmc.getCondVisibility('Window.IsActive(videos)'):
        return False
    # Avoid changing another container if the user navigated away while loading.
    if plugin_url:
        folder = xbmc.getInfoLabel('Container.FolderPath')
        if folder.split('?', 1)[0].rstrip('/') != plugin_url.split('?', 1)[0].rstrip('/'):
            return False
        if match_query and parse_qs(urlsplit(folder).query) != parse_qs(urlsplit(plugin_url).query):
            return False
    xbmc.executebuiltin('Container.SetViewMode({})'.format(int(text)))
    return True
