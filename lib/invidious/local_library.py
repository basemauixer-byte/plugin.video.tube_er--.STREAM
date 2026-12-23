"""Offline playlist snapshots and explicit, bounded refresh policy."""
from contextlib import closing
from pathlib import Path
from os import replace
from tempfile import NamedTemporaryFile
import json
import math
import re
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit, urlencode

MAX_PLAYLISTS = 500
MAX_VIDEOS = 10000
MAX_IMPORT_BYTES = 50 * 1024 * 1024


class Conflict(ValueError): pass
class Cancelled(Exception): pass


class SnapshotError(ValueError):
    """Fixed reason codes and numeric context, safe to include in Kodi logs."""
    MESSAGES = {
        'response': 'Playlist response is unavailable',
        'snapshot_size': 'Playlist size is unsupported or changed during refresh',
        'page_size': 'Playlist size is invalid or changed during refresh',
        'incomplete': 'Incomplete playlist response',
        'pagination': 'Playlist pagination did not advance',
        'too_large': 'Playlist is too large',
        'entries': 'Invalid playlist entries',
        'row': 'Invalid playlist row',
        'snapshot_limit': 'Playlist page limit exceeded',
        'source_limit': 'TubeHaus playlist page limit exceeded',
    }

    def __init__(self, code, index, total=None):
        super().__init__(self.MESSAGES[code])
        self.code = code
        self.index = index if type(index) is int and 0 <= index <= MAX_VIDEOS else None
        self.total = total if type(total) is int and 0 <= total <= MAX_VIDEOS else None

    def diagnostic(self):
        return f'reason={self.code}, offset={self.index}, total={self.total}'


def migrate_legacy_library(legacy, destination):
    """Publish a complete SQLite backup, including WAL, without touching legacy."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix='.' + destination.name + '.',
                                suffix='.tmp', delete=False) as target:
            temporary = Path(target.name)
        with (
            closing(sqlite3.connect(legacy.resolve().as_uri() + '?mode=ro', uri=True)) as source,
            closing(sqlite3.connect(temporary)) as target,
        ):
            source.backup(target)
        replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def playlist_id(value):
    value = str(value).strip()
    if '://' in value:
        parts = urlsplit(value)
        if parts.scheme not in ('http', 'https') or parts.hostname not in {
                'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be'}:
            raise ValueError('Unsupported playlist URL')
        value = parse_qs(parts.query).get('list', [''])[0]
    if not re.fullmatch(r'[A-Za-z0-9_-]{10,160}', value) or value.startswith('RD'):
        raise ValueError('A public playlist ID is required; private lists and mixes are not supported')
    return value


def snapshot_id(value):
    """IDs offered by the save-to-local-library shortcut; account lists stay remote."""
    identifier = playlist_id(value)
    if identifier.startswith(('HP', 'IVPL')):
        raise ValueError('Account playlists cannot be saved by this shortcut')
    return identifier


def snapshot_command(url, identifier, title=''):
    try:
        identifier = snapshot_id(identifier)
    except ValueError:
        return None
    return 'RunPlugin(' + url.split('?', 1)[0] + '?' + urlencode({
        'action': 'library_manage', 'op': 'save', 'playlistId': identifier, 'title': title}) + ')'


def _text(value, size=512):
    return re.sub(r'[\x00-\x1f\x7f]', '', str(value or '')).strip()[:size]


def _video(row):
    if not isinstance(row, dict) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', str(row.get('videoId', ''))):
        raise ValueError('Invalid video ID')
    try:
        duration = float(row.get('lengthSeconds') or 0)
        if not math.isfinite(duration) or duration < 0:
            raise ValueError('Invalid duration')
    except (TypeError, OverflowError) as error:
        raise ValueError('Invalid duration') from error
    thumbnails = row.get('videoThumbnails') or []
    images, budget = [], 8192
    if isinstance(thumbnails, list):
        for item in thumbnails[:64]:
            url = item.get('url', '') if isinstance(item, dict) else ''
            if isinstance(url, str) and url and len(url) <= min(4096, budget):
                try:
                    parts = urlsplit(url)
                    port = parts.port
                except ValueError:
                    continue
                if (parts.scheme in ('http', 'https') and parts.hostname and not parts.username and not parts.password
                        and (port is None or 0 <= port <= 65535)):
                    image = {'url': url}
                    for key in ('width', 'height'):
                        if type(item.get(key)) is int and 0 < item[key] <= 100000:
                            image[key] = item[key]
                    if isinstance(item.get('quality'), str):
                        image['quality'] = _text(item['quality'], 32)
                    images.append(image)
                    budget -= len(url)
                    if len(images) == 16:
                        break
    return {'videoId': row['videoId'], 'title': _text(row.get('title')) or row['videoId'],
            'author': _text(row.get('author')), 'lengthSeconds': int(duration),
            'videoThumbnails': images}


def _stored_images(value):
    """Older snapshots store one URL; newer ones retain advertised size choices."""
    if not value:
        return []
    if value.startswith('['):
        return json.loads(value)
    return [{'url': value}]


def _store_images(images):
    if len(images) == 1 and set(images[0]) == {'url'}:
        return images[0]['url']
    return json.dumps(images, ensure_ascii=False, separators=(',', ':')) if images else ''


def _videos(rows):
    if not isinstance(rows, list) or len(rows) > MAX_VIDEOS:
        raise ValueError('Playlist is too large or invalid')
    return [_video(row) for row in rows]


def fetch_snapshot(fetch_page, cancelled=lambda: False, progress=lambda count, total: None, *, preserve_metadata=False, max_items=None):
    """Fetch a full snapshot, or the requested number of leading entries."""
    cursor, total, title, rows = 0, None, '', []
    for _ in range(200):
        if cancelled(): raise Cancelled()
        page = fetch_page(cursor)
        if cancelled(): raise Cancelled()
        if not isinstance(page, dict) or page.get('error') or not isinstance(page.get('videos'), list):
            raise SnapshotError('response', cursor, total)
        count = page.get('videoCount')
        if type(count) is not int or not 0 <= count <= MAX_VIDEOS or (total is not None and total != count):
            raise SnapshotError('snapshot_size', cursor, total)
        total = count
        if not title: title = _text(page.get('title'))
        batch = page['videos']
        if not batch:
            if cursor >= total:
                return {'title': title, 'videos': rows}
            raise SnapshotError('incomplete', cursor, total)
        indices = [row.get('index') if isinstance(row, dict) else None for row in batch]
        if (any(type(index) is not int for index in indices)
                or indices != list(range(cursor, cursor + len(batch))) or indices[-1] >= total):
            raise SnapshotError('pagination', cursor, total)
        if len(rows) + len(batch) > MAX_VIDEOS:
            raise SnapshotError('too_large', cursor, total)
        try:
            normalized = _videos(batch)
        except (ValueError, TypeError, OverflowError) as error:
            raise SnapshotError('entries', cursor, total) from error
        rows.extend((dict(original, **clean) for original, clean in zip(batch, normalized))
                    if preserve_metadata else normalized)
        cursor = indices[-1] + 1
        progress(len(rows), total)
        if cancelled(): raise Cancelled()
        if max_items is not None and cursor >= max_items:
            return {'title': title, 'videos': rows[:max_items]}
        if cursor >= total:
            return {'title': title, 'videos': rows}
    raise SnapshotError('snapshot_limit', cursor, total)


class Library:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS playlists (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, source_title TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL, updated INTEGER NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS videos (
                    playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL, video_id TEXT NOT NULL, title TEXT NOT NULL,
                    author TEXT NOT NULL, duration INTEGER NOT NULL, thumbnail TEXT NOT NULL,
                    PRIMARY KEY(playlist_id, position));
            ''')

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=5)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def list(self):
        with closing(self._connect()) as db:
            return [dict(row) for row in db.execute('''SELECT p.*,
                (SELECT COUNT(*) FROM videos v WHERE v.playlist_id=p.id) AS count
                FROM playlists p ORDER BY p.position,p.id''')]

    def get(self, identifier, *, offset=0, limit=None):
        # Bind only SQLite's signed integer range, even for a malformed widget URL.
        offset = max(0, min(2**63-1, int(offset)))
        if limit is not None:
            limit = max(0, min(2**63-1, int(limit)))
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            row = db.execute('SELECT * FROM playlists WHERE id=?', (identifier,)).fetchone()
            if row is None: raise KeyError(identifier)
            result = dict(row)
            result['count'] = db.execute('SELECT COUNT(*) FROM videos WHERE playlist_id=?', (identifier,)).fetchone()[0]
            # The primary key (playlist_id, position) serves ordered page reads.
            query = 'SELECT * FROM videos WHERE playlist_id=? ORDER BY position'
            params = [identifier]
            if limit is not None or offset:
                query += ' LIMIT ? OFFSET ?'
                params += [-1 if limit is None else limit, offset]
            result['videos'] = [
                {'videoId': v['video_id'], 'title': v['title'], 'author': v['author'],
                 'lengthSeconds': v['duration'],
                 'videoThumbnails': _stored_images(v['thumbnail'])}
                for v in db.execute(query, params)]
            return result

    def add(self, source, name=''):
        identifier = playlist_id(source)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM playlists WHERE id=?', (identifier,)).fetchone():
                return identifier
            if db.execute('SELECT COUNT(*) FROM playlists').fetchone()[0] >= MAX_PLAYLISTS:
                raise ValueError('Library is full')
            position = db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM playlists').fetchone()[0]
            db.execute('INSERT INTO playlists(id,name,position) VALUES(?,?,?)',
                       (identifier, _text(name) or identifier, position))
        return identifier

    def rename(self, identifier, name):
        name = _text(name)
        if not name: raise ValueError('A name is required')
        with closing(self._connect()) as db, db:
            db.execute('UPDATE playlists SET name=?,revision=revision+1 WHERE id=?', (name, identifier))

    def move(self, identifier, delta):
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ids = [row[0] for row in db.execute('SELECT id FROM playlists ORDER BY position,id')]
            old = ids.index(identifier)
            new = max(0, min(len(ids)-1, old + (1 if delta > 0 else -1)))
            ids.insert(new, ids.pop(old))
            db.executemany('UPDATE playlists SET position=? WHERE id=?', enumerate(ids))

    def remove(self, identifier):
        with closing(self._connect()) as db, db:
            db.execute('DELETE FROM playlists WHERE id=?', (identifier,))

    @staticmethod
    def _save_videos(db, identifier, rows):
        db.execute('DELETE FROM videos WHERE playlist_id=?', (identifier,))
        # SQLite consumes each row inside the existing transaction. Avoid a
        # second full list of tuples and serialized artwork for large snapshots.
        db.executemany('INSERT INTO videos VALUES(?,?,?,?,?,?,?)', (
            (identifier, index, row['videoId'], row['title'], row['author'], row['lengthSeconds'],
             _store_images(row['videoThumbnails']))
            for index, row in enumerate(rows)))

    def replace(self, identifier, snapshot, expected_revision):
        rows = _videos(snapshot.get('videos'))
        title = _text(snapshot.get('title'))
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute('''UPDATE playlists SET source_title=?,updated=?,revision=revision+1,
                name=CASE WHEN name=id THEN ? ELSE name END WHERE id=? AND revision=?''',
                (title, int(time.time()), title or identifier, identifier, expected_revision)).rowcount
            if not changed: raise Conflict('Playlist changed or was removed during refresh')
            self._save_videos(db, identifier, rows)

    def export_data(self):
        # One consistent SQLite read transaction, even during concurrent refresh.
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            entries = []
            for row in db.execute('SELECT id,name,source_title,updated FROM playlists ORDER BY position,id'):
                entry = dict(row)
                entry['videos'] = [_video({'videoId': v['video_id'], 'title': v['title'], 'author': v['author'],
                                          'lengthSeconds': v['duration'], 'videoThumbnails': _stored_images(v['thumbnail'])})
                                   for v in db.execute('SELECT * FROM videos WHERE playlist_id=? ORDER BY position', (row['id'],))]
                entries.append(entry)
            return {'version': 1, 'playlists': entries}

    def import_data(self, document):
        if not isinstance(document, dict) or document.get('version') != 1:
            raise ValueError('Unsupported library format')
        entries = document.get('playlists')
        if not isinstance(entries, list) or len(entries) > MAX_PLAYLISTS:
            raise ValueError('Invalid library')
        prepared = []
        for entry in entries:
            if not isinstance(entry, dict): raise ValueError('Invalid playlist entry')
            identifier = playlist_id(entry.get('id', ''))
            updated = entry.get('updated', 0)
            if type(updated) is not int or not 0 <= updated <= 2**63-1: raise ValueError('Invalid timestamp')
            prepared.append((identifier, _text(entry.get('name')) or identifier,
                             _text(entry.get('source_title')), updated, _videos(entry.get('videos', []))))
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            existing = {row[0] for row in db.execute('SELECT id FROM playlists')}
            if len(existing | {row[0] for row in prepared}) > MAX_PLAYLISTS:
                raise ValueError('Library is full')
            position = db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM playlists').fetchone()[0]
            imported = 0
            for identifier, name, title, updated, rows in prepared:
                if identifier in existing: continue
                db.execute('INSERT INTO playlists(id,name,source_title,position,updated) VALUES(?,?,?,?,?)',
                           (identifier, name, title, position, updated))
                self._save_videos(db, identifier, rows)
                existing.add(identifier)
                position += 1
                imported += 1
            return imported

    def import_links(self, text):
        ids = [playlist_id(line.strip()) for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
        if not ids: raise ValueError('No playlist links found')
        return self.import_data({'version': 1, 'playlists': [{'id': identifier} for identifier in ids]})
