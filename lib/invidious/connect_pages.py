"""One-page lookahead for TubeHaus music. Never retain signed audio URLs."""
from concurrent.futures import Future
from threading import Thread
from time import monotonic

LIBRARY_SIZE = 15
PAGE_SIZES = (20, 40, 60, 80, 100)
DEFAULT_PAGE_SIZE = PAGE_SIZES[0]


def track_page_size(value):
    # Kodi returns integer settings as strings through Addon.getSetting.
    return next((n for n in PAGE_SIZES if str(n) == str(value)), DEFAULT_PAGE_SIZE)


class NextPage:
    """Calls from the Kodi service are serialized by its backend lock."""

    def __init__(self):
        self.pending = None
        self.key = None
        self.deadline = 0

    def warm(self, key, load, ttl):
        if self.pending is not None and not self.pending.done():
            return
        if self.key == key and monotonic() < self.deadline:
            return

        future = Future()
        self.pending = future
        self.key = key
        self.deadline = monotonic() + min(300, ttl)

        def fetch():
            try:
                future.set_result(load())
            except Exception:  # noqa: BLE001 - speculative failure is retried in foreground
                # A failed speculative read must not break normal navigation.
                future.set_result(None)

        try:
            Thread(target=fetch, name='TUBEER-connect-page', daemon=True).start()
        except RuntimeError:
            future.set_result(None)

    def take(self, key):
        if self.pending is None or self.key != key or monotonic() >= self.deadline:
            return None
        self.key = None
        return self.pending.result()


class ChartPages:
    """Reuse source metadata independently of the visible track page size."""

    def __init__(self):
        from threading import Lock
        self.lock = Lock()
        self.pages = {}

    def clear(self):
        with self.lock:
            self.pages.clear()

    def read(self, key, ttl, fetch):
        if not ttl:
            return fetch()
        with self.lock:
            now = monotonic()
            self.pages = {k: v for k, v in self.pages.items() if v[0] > now}
            cached = self.pages.get(key)
            if cached:
                return cached[1]
        page = fetch()
        if not isinstance(page, dict) or page.get('error'):
            return page
        videos = page.get('videos')
        total = page.get('videoCount')
        if not isinstance(videos, list) or type(total) is not int or not videos:
            return page
        # Cache only the fields used for display and playlist_window validation.
        fields = ('videoId', 'title', 'author', 'authorId', 'artist', 'lengthSeconds', 'len', 'index', 'error')
        result = {'title': page.get('title'), 'videoCount': total, 'videos': []}
        for row in videos:
            if not isinstance(row, dict):
                return page
            result['videos'].append({k: row[k] for k in fields if k in row})
        with self.lock:
            if len(self.pages) >= 8:
                del self.pages[next(iter(self.pages))]
            self.pages[key] = (now + min(300, ttl), result)
        return result
