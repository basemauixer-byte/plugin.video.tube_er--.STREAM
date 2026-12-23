"""TubeHaus musicHome sections, resolved only after opening a folder."""
import re

SECTIONS = (
    (56274, 'quick'),
    (56275, 'recent'),
    (56245, 'likes'),
    (56286, 'mine'),
    (56276, 'opened'),
    (56277, 'recommended'),
    (56278, 'charts'),
    (56279, 'searches'),
    (56280, 'topics'),
)


def library_page(client, token, section, start):
    from .connect_pages import LIBRARY_SIZE

    lists = client.connectLibrary(expected_profile=token) or []
    if section == 'mine':
        # Older and imported playlists do not always have the music flag.
        # Keep distinct playlists even if their display titles are identical.
        own = {}
        for entry in lists:
            pid = entry.get('playlistId') if isinstance(entry, dict) else None
            if isinstance(pid, str) and re.fullmatch(r'HP[A-Za-z0-9_-]{1,98}', pid):
                own.setdefault(pid, entry)
        lists = sorted(own.values(), key=lambda p: (
            p.get('music') is True, p['updated'] if type(p.get('updated')) is int else 0
        ), reverse=True)
    return {'videoCount': len(lists), 'videos': lists[start:start + LIBRARY_SIZE]}


def quick_picks(client, token, seed=''):
    from .connect_ui import ID, tracks

    if not seed:
        state = client.serverMusic('state', expected_profile=token) or {}
        recent = state.get('recent')
        first = tracks(recent[:1]) if isinstance(recent, list) else []
        if not first:
            return '', []
        seed = first[0]['id']
    if not ID.fullmatch(seed):
        return '', []
    data = client.serverMusic('mix', {'v': seed, 'list': 'RDAMVM' + seed}, expected_profile=token) or {}
    # Match the web's 20 suggestions. Pin the seed for shuffle if history changes.
    songs = [s for s in tracks(data.get('songs')) if s['id'] != seed]
    return seed, songs[:20]


def cards(client, token, section):
    if section == 'recommended':
        # The web pins NOW-FAVOURITE. Resolve it in the current library only.
        from unicodedata import normalize

        for entry in client.connectLibrary(expected_profile=token) or []:
            title = entry.get('title') or ''
            if (normalize('NFKC', title).strip().casefold() == 'now-favourite'
                    and re.fullmatch(r'HP[A-Za-z0-9_-]{1,98}', entry.get('playlistId') or '')):
                return [{key: entry.get(key) for key in ('playlistId', 'title', 'videoCount', 'playlistThumbnail')}]
        return []
    state = client.serverMusic('state', expected_profile=token) or {}
    entries = state.get(section)
    result = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str):
            continue
        key = entry['id'].strip()
        if section == 'searches' and key:
            result.append({'q': key[:200]})
            if len(result) == 10:
                break
        elif (section == 'opened' and entry.get('kind') in ('album', 'artist')
              and re.fullmatch(r'[A-Za-z0-9_-]{2,150}', key) and isinstance(entry.get('title'), str)):
            result.append({'kind': entry['kind'], 'id': key, 'title': entry['title'][:300],
                           'thumb': entry.get('art')})
    return result
