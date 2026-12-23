"""Bounded recommendations from playback metadata and a small trend snapshot."""
import re
from collections import Counter

VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
SNAPSHOT_TTL = 7 * 86400
MUSIC_STARTER_PLAYLIST = 'PL4fGSI1pDJn61unMfmrUSz68RT8IFFnks'


def candidates(raw, limit=30):
    rows = []
    seen = set()
    for video in raw if isinstance(raw, list) else ():
        identifier = video.get('videoId') if isinstance(video, dict) else None
        if (not isinstance(identifier, str) or not VIDEO_ID.fullmatch(identifier)
                or identifier in seen or video.get('liveNow') or video.get('isShort')):
            continue
        seen.add(identifier)
        row = {'videoId': identifier}
        for key in ('title', 'author', 'authorId'):
            if isinstance(value := video.get(key), str):
                row[key] = value[:300]
        duration = video.get('lengthSeconds')
        if isinstance(duration, int) and duration >= 0:
            row['lengthSeconds'] = duration
        rows.append(row)
        if len(rows) == limit:
            break
    return rows


def rank(batches, trending, seen, limit):
    related = Counter(row['videoId'] for batch in batches for row in batch)
    ordered = sorted((row for batch in batches for row in batch),
                     key=lambda row: -related[row['videoId']])
    output, authors = [], Counter()
    seen = set(seen)
    for row in [*ordered, *trending]:
        identifier = row['videoId']
        author = row.get('authorId') or row.get('author') or identifier
        if identifier in seen or authors[author] >= 3:
            continue
        seen.add(identifier)
        authors[author] += 1
        output.append(row)
        if len(output) >= limit:
            break
    return output


def snapshot(saved, *, now, interval, fetch):
    """Keep the last successful rows and throttle retries as well as successes."""
    if now - saved.get('attempted', 0) < interval:
        return saved
    fresh = candidates(fetch())
    return {'attempted': now, 'rows': fresh or saved.get('rows', [])}
