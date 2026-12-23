"""Paths and serialized migrations for persistent TUBE.ER data."""
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import xbmcvfs

DATA_ROOT = 'special://masterprofile/DATA--TUBE/'
DOWNLOAD_PATH = 'special://userdata/DATA--TUBE/DOWNLOAD'


def data_path(*parts):
    return Path(xbmcvfs.translatePath(DATA_ROOT)).joinpath(*parts)


def profile_state_path(profile, filename):
    # Keep Kodi profiles separate when they share the master userdata directory.
    key = sha256(str(Path(profile).resolve()).encode()).hexdigest().upper()
    return data_path('STATE', key, filename.upper())


def migrate_once(source, target, copy):
    if target.exists() or not source.is_file():
        return
    guard = data_path('STATE', 'MIGRATION.SQLITE')
    guard.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(guard, timeout=10)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            copy(source, target)
