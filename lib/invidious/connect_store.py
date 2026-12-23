"""Write only to the selected TubeHaus account. Music likes are separate from video likes."""

import json
import re

VIDEO = re.compile(r'[A-Za-z0-9_-]{11}')


def song_data(row):
    if not isinstance(row, dict):
        raise TypeError('Missing song')
    identifier = row.get('id') or row.get('videoId')
    if not isinstance(identifier, str) or not VIDEO.fullmatch(identifier):
        raise ValueError('Invalid song')
    length = max(0, min(int(row.get('len') or row.get('lengthSeconds') or 0), 86400))
    return {
        'id': identifier,
        'title': str(row.get('title') or identifier)[:300],
        'artist': str(row.get('artist') or row.get('author') or '')[:200],
        'artistId': str(row.get('artistId') or row.get('authorId') or '')[:100],
        'album': str(row.get('album') or '')[:300],
        'len': length,
        'art': f'https://i.ytimg.com/vi/{identifier}/hqdefault.jpg',
    }


def video_data(song):
    return {
        'id': song['id'],
        'title': song['title'],
        'author': song['artist'],
        'authorId': song['artistId'],
        'len': song['len'],
    }


def save(native, op, row, destination='', name=''):
    song = song_data(row)
    if op in ('like', 'unlike', 'recent'):
        section = 'recent' if op == 'recent' else 'likes'
        body = {'drop': song['id']} if op == 'unlike' else {'item': song}
        result = native.post('/api/p/yt/mstate', {'k': section, **body})
        values = result.get(section)
        return isinstance(values, list) and (
            any(isinstance(v, dict) and v.get('id') == song['id'] for v in values) == (op != 'unlike')
        )
    if op == 'new' and name.strip():
        result = native.post('/api/p/yt/pl/new', {'title': name.strip()[:150], 'music': True, 'video': video_data(song)})
        return bool(result.get('ok') and result.get('id'))
    if op == 'add' and re.fullmatch(r'HP[\w-]{1,98}', destination):
        existing = native.library(refresh=True)['playlists'].get(destination)
        if not existing:
            return False
        # The server moves an existing item to the end when added twice.
        if song['id'] in existing.get('ids', []):
            return True
        result = native.post('/api/p/yt/list', {'list': destination, 'video': video_data(song), 'on': True})
        return bool(result.get('ok') and song['id'] in result.get('playlist', {}).get('ids', []))
    return False


def copy_playlist(native, read, identifier, name, current):
    if not name.strip() or not re.fullmatch(r'[A-Za-z0-9_-]{2,100}', identifier):
        return False
    items = []
    count = None
    while current():
        page = read(identifier, len(items), 100)
        if not isinstance(page, dict):
            return False
        total = int(page.get('videoCount') or 0)
        if not 0 < total <= 5000 or (count is not None and total != count):
            return False
        count = total
        batch = page.get('videos')
        if not batch or len(items) + len(batch) > total:
            return False
        items.extend(video_data(song_data(v)) for v in batch)
        if len(items) == total:
            break
    if not current() or not items or len(items) != count:
        return False
    # TubeHaus 2.10 merges by title and promotes the destination to music.
    # Never reclassify or append to an existing video playlist by accident.
    title = name.strip()[:150]
    existing = native.library(refresh=True)['playlists']
    if not current() or any(p.get('title') == title for p in existing.values()):
        return False
    payload = {
        'format': 'tubehaus-backup',
        'playlists': {'new': {'title': title, 'music': True, 'items': items}},
    }
    result = native.post('/api/p/yt/import', {'text': json.dumps(payload, ensure_ascii=False)})
    return result.get('format') == 'tubehaus' and not result.get('dry') and result.get('playlists') in (0, 1)
