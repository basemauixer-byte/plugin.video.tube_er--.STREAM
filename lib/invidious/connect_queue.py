"""Prepare a native Chrome music queue without importing the video plugin."""

import json

from .backend import read_backend

MAX_BATCH = 40


def queue_rows(url, tracks='', offset='0', warm=''):
    if read_backend().kind != 'tubehaus' or not isinstance(tracks, str) or len(tracks) > 40000:
        return []
    try:
        values = json.loads(tracks)
        start = int(offset)
    except (TypeError, ValueError):
        return []
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_BATCH or not 0 <= start <= 500 - len(values):
        return []

    from .connect_ui import rows, tracks as normalize

    songs = normalize(values)
    if len(songs) != len(values):
        return []
    result = rows(url, songs, start, local=True)
    if len(result) != len(songs):
        return []
    if warm and isinstance(warm, str) and len(warm) <= 3 and warm.isascii() and warm.isdecimal():
        index = int(warm) - start
        if 0 <= index < len(result):
            from .resource_proxy import prefetch_audio
            prefetch_audio(result[index][0])
    return result
