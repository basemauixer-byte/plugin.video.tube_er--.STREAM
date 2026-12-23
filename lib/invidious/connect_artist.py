"""Reuse exact artist matches from Kodi's library for live Connect audio."""

import json

import xbmc

from .connect_audio import artist_mbids


def local_artist(name):
    try:
        request = {
            'jsonrpc': '2.0',
            'method': 'AudioLibrary.GetArtists',
            'id': 1,
            'params': {
                'albumartistsonly': False,
                'properties': ['musicbrainzartistid', 'fanart'],
                'limits': {'start': 0, 'end': 2},
                'filter': {'field': 'artist', 'operator': 'is', 'value': name},
            },
        }
        result = json.loads(xbmc.executeJSONRPC(json.dumps(request))).get('result', {})
        artists = result.get('artists') or []
        if len(artists) == 1 and result.get('limits', {}).get('total', 1) == 1:
            artist = artists[0]
            if str(artist.get('artist') or artist.get('label') or '').strip().casefold() == name.casefold():
                fanart = artist.get('fanart')
                return artist_mbids(artist), fanart if isinstance(fanart, str) else ''
    except (TypeError, ValueError, AttributeError, RuntimeError):
        pass
    return [], ''


def playback_credit(song, lookup=local_artist):
    name = (song.get('artist') or '').strip()
    if not name or not xbmc.getCondVisibility('System.HasAddon(script.artistslideshow)'):
        return song
    mbids, fanart = lookup(name)
    known = artist_mbids(song)
    if not (mbids or fanart) or (known and mbids and known != mbids):
        return song
    return dict(song, musicbrainzartistid=known or mbids, artist_fanart=fanart)
