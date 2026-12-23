"""Complete public playlist metadata, following only its own YouTube continuation."""
import json
import re
from contextlib import closing

import requests

from .local_library import Cancelled, SnapshotError, MAX_IMPORT_BYTES, MAX_VIDEOS, _video, snapshot_id


ORIGIN = 'https://www.youtube.com'


def _values(root, key):
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if key in node:
                yield node[key]
            stack.extend(reversed(list(node.values())))
        elif isinstance(node, list):
            stack.extend(reversed(node))


def _text(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ''
    for key in ('simpleText', 'content'):
        if isinstance(value.get(key), str):
            return value[key]
    return ''.join(row.get('text', '') for row in value.get('runs', []) if isinstance(row, dict))


def _read(session, method, path, cancelled, **kwargs):
    if cancelled():
        raise Cancelled()
    with session.request(method, ORIGIN + path, timeout=(5, 20), allow_redirects=False,
                         stream=True, **kwargs) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise SnapshotError('response', 0)
        data = bytearray()
        for chunk in response.iter_content(65536):
            if cancelled():
                raise Cancelled()
            if len(data) + len(chunk) > MAX_IMPORT_BYTES:
                raise SnapshotError('too_large', 0)
            data.extend(chunk)
        if cancelled():
            raise Cancelled()
        return bytes(data)


def _initial(html):
    decoder = json.JSONDecoder()
    match = re.search(r'(?:var\s+)?ytInitialData\s*=\s*|window\["ytInitialData"\]\s*=\s*', html)
    if match is None:
        raise SnapshotError('response', 0)
    data, _ = decoder.raw_decode(html, match.end())
    config = {}
    for match in re.finditer(r'ytcfg\.set\(\s*', html):
        try:
            value, _ = decoder.raw_decode(html, match.end())
        except ValueError:
            continue
        if isinstance(value, dict):
            config.update(value)
    client = (config.get('INNERTUBE_CONTEXT') or {}).get('client') or {}
    if not isinstance(data, dict) or client.get('clientName') != 'WEB' or not client.get('clientVersion'):
        raise SnapshotError('response', 0)
    # Only the public WEB client fields are needed, not the page's account data.
    context = {'client': {key: client[key] for key in ('clientName', 'clientVersion', 'visitorData') if key in client}}
    context['client'].update(hl='en', gl='US')
    return data, context


def _first_items(data, identifier):
    contents = data.get('contents') or {}
    own = [row for row in _values(contents, 'itemSectionRenderer')
           if isinstance(row, dict) and row.get('targetId') == identifier]
    if not own:
        own = [row for row in _values(contents, 'playlistVideoListRenderer')
               if isinstance(row, dict) and row.get('playlistId', identifier) == identifier]
    if len(own) != 1 or not isinstance(own[0].get('contents'), list):
        raise SnapshotError('response', 0)
    return own[0]['contents'], own[0].get('targetId') or identifier


def _next_items(data, target, index):
    if not isinstance(data, dict) or data.get('error'):
        raise SnapshotError('response', index)
    actions = [row for row in _values(data, 'appendContinuationItemsAction')
               if isinstance(row, dict) and row.get('targetId') == target]
    if len(actions) == 1 and isinstance(actions[0].get('continuationItems'), list):
        return actions[0]['continuationItems']
    # Older WEB responses use a named playlist continuation instead of actions.
    continuations = [row for row in _values(data, 'playlistVideoListContinuation') if isinstance(row, dict)]
    if not actions and len(continuations) == 1 and isinstance(continuations[0].get('contents'), list):
        return continuations[0]['contents']
    raise SnapshotError('response', index)


def _count(data):
    header = data.get('header') or {}
    candidates = [_text(row) for row in _values(header, 'numVideosText')]
    for text in candidates:
        if re.fullmatch(r'[\d,\s\u00a0]+', text) and re.search(r'\d', text):
            return int(re.sub(r'\D', '', text))
    for model in _values(header, 'pageHeaderViewModel'):
        if isinstance(model, dict):
            candidates.extend(text for text in _values(model.get('metadata') or {}, 'content')
                              if isinstance(text, str))
    for text in candidates:
        match = re.fullmatch(r'\s*([\d,\s\u00a0]+)\s+videos?\s*', text, re.I)
        if match and re.search(r'\d', match[1]):
            return int(re.sub(r'\D', '', match[1]))
    return None


def _entry(kind, value):
    if not isinstance(value, dict):
        raise SnapshotError('entries', 0)
    if kind == 'lockupViewModel':
        if value.get('contentType') not in (None, 'LOCKUP_CONTENT_TYPE_VIDEO'):
            raise SnapshotError('entries', 0)
        identifier = value.get('contentId')
        meta = (value.get('metadata') or {}).get('lockupMetadataViewModel') or {}
        title = _text(meta.get('title'))
        images = (((value.get('contentImage') or {}).get('thumbnailViewModel') or {}).get('image') or {}).get('sources') or []
        author = ''
        for part in _values(meta.get('metadata') or {}, 'metadataParts'):
            for item in part if isinstance(part, list) else []:
                if any(isinstance(cid, str) and re.fullmatch(r'UC[\w-]{22}', cid)
                       for cid in _values(item, 'browseId')):
                    author = _text(item.get('text'))
                    break
            if author:
                break
        duration = 0
        for badge in _values(value.get('contentImage') or {}, 'thumbnailBadgeViewModel'):
            text = _text(badge.get('text')) if isinstance(badge, dict) else ''
            if re.fullmatch(r'\d+(?::\d{1,2}){1,2}', text):
                for number in text.split(':'):
                    duration = duration * 60 + int(number)
                break
    else:
        identifier, title = value.get('videoId'), _text(value.get('title'))
        author = _text(value.get('shortBylineText') or value.get('longBylineText'))
        images = (value.get('thumbnail') or {}).get('thumbnails') or []
        duration = value.get('lengthSeconds') or 0
        if not duration:
            text = _text(value.get('lengthText'))
            if re.fullmatch(r'\d+(?::\d{1,2}){1,2}', text):
                for number in text.split(':'):
                    duration = duration * 60 + int(number)
    if value.get('isPlayable') is False or title in ('[Private video]', '[Deleted video]', 'Private video', 'Deleted video'):
        return None
    return _video({'videoId': identifier, 'title': title, 'author': author,
                   'lengthSeconds': duration, 'videoThumbnails': images})


def fetch_youtube_snapshot(identifier, *, cancelled=lambda: False, progress=lambda count, total: None):
    """Return only after the selected public playlist reaches its actual end.

    Missing/private entries are omitted as requested; malformed data, mismatched
    targets, HTTP errors and cancellation never publish a partial result.
    No playback extraction, subtitle options, account cookies or persistent API cache.
    """
    identifier = snapshot_id(identifier)
    rows, skipped, visited, seen_tokens = [], 0, 0, set()
    with closing(requests.Session()) as session:
        session.headers.update({'Accept-Language': 'en-US,en;q=0.9'})
        # Same public consent cookie used by yt-dlp, without account cookies.
        session.cookies.set('SOCS', 'CAI', domain='.youtube.com', secure=True)
        html = _read(session, 'GET', '/playlist', cancelled,
                     params={'list': identifier, 'hl': 'en', 'gl': 'US'}).decode('utf-8')
        data, context = _initial(html)
        items, target = _first_items(data, identifier)
        declared = _count(data)
        unavailable_notice = any('unavailable videos are hidden' in _text(text).lower()
                                 for text in _values(data.get('alerts') or [], 'text'))
        title = _text(((data.get('metadata') or {}).get('playlistMetadataRenderer') or {}).get('title'))
        for _ in range(200):
            token = None
            for item in items:
                if cancelled():
                    raise Cancelled()
                if not isinstance(item, dict):
                    raise SnapshotError('entries', len(rows), declared)
                kinds = [key for key in ('playlistVideoRenderer', 'playlistPanelVideoRenderer', 'lockupViewModel') if key in item]
                if len(kinds) == 1:
                    visited += 1
                    if visited > MAX_VIDEOS:
                        raise SnapshotError('too_large', len(rows), declared)
                    video = _entry(kinds[0], item[kinds[0]])
                    if video is None:
                        skipped += 1
                    else:
                        rows.append(video)
                elif any(key in item for key in ('continuationItemRenderer', 'continuationItemViewModel')):
                    tokens = [value for value in _values(item, 'token') if isinstance(value, str) and value]
                    if len(set(tokens)) != 1 or token is not None:
                        raise SnapshotError('pagination', len(rows), declared)
                    token = tokens[0]
                elif not any(key in item for key in ('messageRenderer', 'messageViewModel')):
                    raise SnapshotError('entries', len(rows), declared)
            progress(len(rows), declared if declared is not None else visited)
            if cancelled():
                raise Cancelled()
            if token is None:
                if declared is not None and declared > len(rows) + skipped and not unavailable_notice:
                    raise SnapshotError('incomplete', len(rows), declared)
                return {'title': title, 'videos': rows, 'source_count': declared if declared is not None else visited,
                        'unavailable_count': max(skipped, (declared or visited) - len(rows))}
            if token in seen_tokens:
                raise SnapshotError('pagination', len(rows), declared)
            seen_tokens.add(token)
            payload = _read(session, 'POST', '/youtubei/v1/browse?prettyPrint=false', cancelled,
                            json={'context': context, 'continuation': token})
            items = _next_items(json.loads(payload), target, len(rows))
    raise SnapshotError('snapshot_limit', len(rows), declared)
