"""Reuse legacy subtitle filenames only while preparing one directory."""
from contextlib import contextmanager
from contextvars import ContextVar
import os


_listings = ContextVar('tube_er_subtitle_listings', default=None)


@contextmanager
def directory_subtitles():
    token = _listings.set({})
    try:
        yield
    finally:
        _listings.reset(token)


def find_subtitle_files(directory, video_id):
    """Keep listing order and prefix matching; standalone playback stays fresh."""
    listings = _listings.get()
    if listings is None:
        return [name for name in os.listdir(directory)
                if name.startswith(video_id) and name.endswith('.vtt')]

    directory = os.fspath(directory)
    stat = os.stat(directory)
    signature = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    cached = listings.get(directory)
    if cached is None or cached[0] != signature:
        names = [name for name in os.listdir(directory) if name.endswith('.vtt')]
        indexed = {}
        for name in names:
            indexed.setdefault(name[:11], []).append(name)
        cached = (signature, names, indexed)
        listings[directory] = cached

    if len(video_id) == 11:
        return list(cached[2].get(video_id, ()))
    return [name for name in cached[1] if name.startswith(video_id)]
