"""Adapt TubeHaus public source pages to the addon's absolute playlist windows."""
from .local_library import Cancelled, SnapshotError


SOURCE_PAGE_SIZE = 100
MAX_SOURCE_PAGE = 50


def playlist_window(fetch_page, index=0, limit=100, *, cancelled=lambda: False):
    """Fetch only needed pages; retain server positions and reject ambiguous data.

    TubeHaus accepts ``page``, ignores ``index``/``limit``, and clamps at page50.
    Native private lists and Invidious use their own offset-based transports.
    This adapter deliberately has no cache: explicit Library refresh stays fresh.
    """
    if type(index) not in (int, str) or type(limit) not in (int, str):
        raise ValueError('Invalid playlist window')
    index, limit = int(index), int(limit)
    if index < 0 or not 1 <= limit <= 10000:
        raise ValueError('Invalid playlist window')
    result, rows, total = None, [], None
    cursor = index
    while len(rows) < limit:
        if cancelled(): raise Cancelled()
        number, offset = divmod(cursor, SOURCE_PAGE_SIZE)
        if number >= MAX_SOURCE_PAGE:
            raise SnapshotError('source_limit', cursor, total)
        page = fetch_page(number + 1)
        if cancelled(): raise Cancelled()
        if not isinstance(page, dict) or page.get('error') or not isinstance(page.get('videos'), list):
            raise SnapshotError('response', cursor, total)
        count, batch = page.get('videoCount'), page['videos']
        if (type(count) is not int or count < 0 or (total is not None and count != total)
                or len(batch) > min(SOURCE_PAGE_SIZE, max(0, count - number * SOURCE_PAGE_SIZE))):
            raise SnapshotError('page_size', cursor, total)
        total = count
        if result is None:
            result = dict(page)
        if cursor >= total:
            break
        selected = batch[offset:offset + min(limit - len(rows), total - cursor)]
        if not selected:
            raise SnapshotError('incomplete', cursor, total)
        for position, row in enumerate(selected, cursor):
            if not row:
                continue  # Keep unavailable slots in the original source window.
            if not isinstance(row, dict):
                raise SnapshotError('row', position, total)
            identifier, source_index = row.get('videoId'), row.get('index')
            if ((identifier and (not isinstance(identifier, str) or row.get('error')))
                    or (source_index is not None and (type(source_index) is not int or source_index != position))):
                raise SnapshotError('pagination', position, total)
        rows.extend(selected)
        cursor += len(selected)
        # A short source page cannot be bridged by jumping to the next 100-row
        # boundary: that would silently skip missing positions.
        if cursor >= total or len(batch) < SOURCE_PAGE_SIZE:
            break
    result['videos'] = rows
    return result
