"""Stable, independent video rows for AF3 search and generated radio."""
from copy import deepcopy
import math
import re


def search_rows(data):
    """Validate before caching; callers may safely shuffle or edit the result."""
    if not isinstance(data, list):
        raise ValueError('Invalid search response')
    rows = []
    for video in data:
        if not isinstance(video, dict) or 'error' in video:
            raise ValueError('Invalid search video')
        video_id = video.get('videoId')
        if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            raise ValueError('Invalid search video identity')
        row = {'videoId': video_id}
        for key, default in (('title', video_id), ('author', ''), ('description', '')):
            value = video.get(key)
            if value is not None and not isinstance(value, str):
                raise ValueError('Invalid search text')
            row[key] = value or default
        author_id = video.get('authorId')
        if isinstance(author_id, str) and re.fullmatch(r'[A-Za-z0-9_-]+', author_id):
            row['authorId'] = author_id
        duration = video.get('lengthSeconds')
        try:
            duration = 0 if duration is None else float(duration)
            if isinstance(video.get('lengthSeconds'), bool) or not math.isfinite(duration):
                raise ValueError
            row['lengthSeconds'] = max(0, int(duration))
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError('Invalid search duration') from error
        row['published'] = video.get('published')
        row['videoThumbnails'] = deepcopy(video.get('videoThumbnails') or [])
        rows.append(row)
    return rows
