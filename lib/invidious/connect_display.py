"""Music presentation shared by Kodi, Chorus and Yatse via Files.GetDirectory."""

from urllib.parse import urlencode

import xbmcgui

from .connect_audio import artist_mbids


def song_label(song):
    title, artist = song['title'], song.get('artist')
    return f'{artist} – {title}' if artist and not title.casefold().startswith(artist.casefold()) else title


def manage_path(url, selected, op, **params):
    return url + '?' + urlencode(dict(action='connect_manage', ns=selected.namespace, op=op, **params))


def track_path(url, selected, song, op='track'):
    return manage_path(
        url,
        selected,
        op,
        **{k: song.get(k) or '' for k in ('id', 'title', 'artist', 'artistId', 'album', 'len')},
    )


def menu_item(url, selected, song, label=None):
    if label is None:
        from nuttig import localizedString
        label = localizedString(56257)
    path = track_path(url, selected, song)
    return (label, f'ActivateWindow(Music,"{path}",return)')


def favourite_item(url, selected, song, label, liked):
    # A context action has no directory handle. Keep the current music list open.
    path = track_path(url, selected, song, 'unlike' if liked else 'like')
    return (label, f'RunPlugin("{path}")')


def item(song, path, *, playback=False):
    li = xbmcgui.ListItem(song_label(song), path=path, offscreen=True)
    return populate(li, song, path, playback=playback)


def populate(li, song, path, *, playback=False):
    # A playlist item is a live Kodi reference. Preserve its path and position.
    title, artist, identifier = song['title'], song['artist'], song['id']
    li.setLabel(song_label(song))
    tag = li.getMusicInfoTag()
    tag.setTitle(title)
    tag.setArtist(artist)
    if mbids := artist_mbids(song):
        tag.setMusicBrainzArtistID(mbids)
    if artist:
        li.setProperty('Artist', artist)
    if song.get('artistId'):
        li.setProperty('TubeER.ArtistId', song['artistId'])
    if song.get('playlist'):
        li.setProperty('TubeER.Playlist', song['playlist'])
    year = str(song.get('year') or '')
    if len(year) == 4 and year.isdecimal() and 1000 <= int(year) <= 2999:
        tag.setYear(int(year))
    if song.get('genre'):
        tag.setGenres([song['genre']])
    if song.get('albumArtist') or artist:
        tag.setAlbumArtist(song.get('albumArtist') or artist)
    tag.setMediaType('song')
    tag.setDuration(song['len'])
    tag.setURL(path)
    if song.get('album'):
        tag.setAlbum(song['album'])
    if song.get('track'):
        tag.setTrack(song['track'])
    details = [artist, song.get('album') or song.get('playlist')]
    if song['len']:
        minutes, seconds = divmod(song['len'], 60)
        details.append(f'{minutes}:{seconds:02d}')
    summary = ' · '.join(part for part in details if part)
    li.setLabel2(summary)
    tag.setComment(song.get('description') or summary)
    # Public thumbnail is credential-free and usable by Kodi image cache and Yatse.
    cover = f'https://i.ytimg.com/vi/{identifier}/hqdefault.jpg'
    background = (song.get('artist_fanart') or f'https://i.ytimg.com/vi/{identifier}/mqdefault.jpg') if playback else ''
    li.setArt({'thumb': cover, 'icon': cover, 'poster': cover, 'album.thumb': cover, 'fanart': background})
    for key in ('fanart_image', 'extrafanart_1'):
        li.setProperty(key, '')
    if path.startswith('plugin://'):
        li.setProperty('ForceResolvePlugin', 'true')
    li.setProperty('playlist_type_hint', '0')
    li.setProperty('IsPlayable', 'true')
    li.setMimeType('audio/mp4')
    li.setContentLookup(False)
    return li
