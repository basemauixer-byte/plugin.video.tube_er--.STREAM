# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: database.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import os
import json
import time
import sqlite3
import threading

import xbmcvfs
import xbmcaddon
from .backend import read_backend


from nuttig import (
    Logger
)





class TubeDatabase:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(TubeDatabase, cls).__new__(cls)
                cls._instance._init_db()
        return cls._instance

    def _init_db(self):
        self.logger = Logger().getLogger(component="database")
        try: db_name = xbmcaddon.Addon("plugin.video.tube_er").getSetting("db.name")
        except: db_name = ""

        if not db_name: db_name = "TUBE--DATABASE.sqlite"

        db_dir = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/DATABASE/')
        if not xbmcvfs.exists(db_dir): xbmcvfs.mkdirs(db_dir)

        db_path = os.path.join(db_dir, db_name)

        # self.logger.info(f"INFO  ::  INITIALISING SQLITE DATABASE  :  {db_path}")

        # SQLite serializes statements, but a shared connection still shares its
        # transaction. Protect reads and complete transactions across workers.
        self._connection_lock = threading.RLock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._history_migration_state = None

        with self._connection_lock, self.conn:
            self.conn.execute('''CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, data TEXT, expires_at INTEGER)''')
            self.conn.execute('CREATE INDEX IF NOT EXISTS api_cache_expiry ON api_cache(expires_at)')
            self.conn.execute('''CREATE TABLE IF NOT EXISTS watch_history (video_id TEXT PRIMARY KEY, data TEXT, added_at INTEGER)''')
            self.conn.execute('''CREATE TABLE IF NOT EXISTS scoped_history (profile TEXT, video_id TEXT, data TEXT, added_at INTEGER, PRIMARY KEY(profile, video_id))''')
            # Keep page reads and oldest-date lookups inside one profile index.
            # Equal dates retain the video-ID order of the existing primary key.
            self.conn.execute('CREATE INDEX IF NOT EXISTS scoped_history_order '
                              'ON scoped_history(profile, added_at DESC, video_id)')
            self.conn.execute('''CREATE TABLE IF NOT EXISTS history_migration (name TEXT PRIMARY KEY, profile TEXT)''')

    def get_cache(self, key):
        try:
            with self._connection_lock:
                row = self.conn.execute("SELECT data FROM api_cache WHERE key = ? AND expires_at > ?", (key, int(time.time()))).fetchone()
            if row: return json.loads(row[0])
        except Exception as e: self.logger.error(f"SQLITE GET ERROR : {e}")
        return None

    def set_cache(self, key, data, ttl_seconds):
        try:
            now = int(time.time())
            expires_at = now + ttl_seconds
            # Serialize before opening a transaction; invalid payloads must not
            # discard a previously usable value or trigger maintenance writes.
            payload = json.dumps(data)
            with self._connection_lock, self.conn:
                # Bound work per write; the expiry index avoids scanning live data.
                self.conn.execute("DELETE FROM api_cache WHERE rowid IN "
                                  "(SELECT rowid FROM api_cache WHERE expires_at <= ? LIMIT 200)", (now,))
                if ttl_seconds <= 0:
                    self.conn.execute("DELETE FROM api_cache WHERE key = ?", (key,))
                else:
                    self.conn.execute("REPLACE INTO api_cache (key, data, expires_at) VALUES (?, ?, ?)", (key, payload, expires_at))
        except Exception as e: self.logger.error(f"SQLITE SET ERROR : {e}")

    def clear_cache(self, prefix=None):
        try:
            with self._connection_lock, self.conn:
                if prefix is None:
                    self.conn.execute("DELETE FROM api_cache")
                else:
                    # Prefixes contain underscores (e.g. tubehaus_read_); these
                    # must be literal characters rather than LIKE wildcards.
                    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    self.conn.execute("DELETE FROM api_cache WHERE key LIKE ? ESCAPE '\\'", (escaped + '%',))
        except: pass

    def _history_profile(self):
        backend = read_backend()
        profile = backend.namespace
        if backend.kind == 'invidious':
            with self._connection_lock:
                # data_version detects commits by other connections; total_changes
                # detects our own writes, including late inserts into legacy data.
                version = self.conn.execute('PRAGMA data_version').fetchone()[0]
                state = (profile, version, self.conn.total_changes)
                if self._history_migration_state != state:
                    with self.conn:
                        self.conn.execute("INSERT OR IGNORE INTO history_migration VALUES ('legacy', ?)", (profile,))
                        owner = self.conn.execute("SELECT profile FROM history_migration WHERE name='legacy'").fetchone()[0]
                        if owner == profile:
                            self.conn.execute("INSERT OR IGNORE INTO scoped_history SELECT ?, video_id, data, added_at FROM watch_history", (profile,))
                        state = (profile, version, self.conn.total_changes)
                    # Publish only after commit. Keep the pre-transaction external
                    # version so a concurrent commit cannot be mistaken for ours.
                    self._history_migration_state = state
        return profile

    def get_missing_history_ids(self, api_ids):
        if not api_ids:
            return []
        profile = self._history_profile()
        try:
            existing = set()
            with self._connection_lock:
                # Leave room for the profile parameter on older SQLite builds.
                for start in range(0, len(api_ids), 200):
                    batch = api_ids[start:start + 200]
                    placeholders = ','.join(['?'] * len(batch))
                    rows = self.conn.execute(f"SELECT video_id FROM scoped_history WHERE profile = ? AND video_id IN ({placeholders})", [profile, *batch]).fetchall()
                    existing.update(row[0] for row in rows)
            return [vid for vid in api_ids if vid not in existing]
        except sqlite3.Error:
            return api_ids

    def sync_history(self, videos_data, page=1):
        if not videos_data:
            return
        profile = self._history_profile()
        try:
            with self._connection_lock, self.conn:
                if page > 1:
                    minimum = self.conn.execute("SELECT MIN(added_at) FROM scoped_history WHERE profile = ?", (profile,)).fetchone()[0]
                    base_time = (minimum or int(time.time())) - 10
                else:
                    base_time = int(time.time())
                for i, vid in enumerate(videos_data):
                    if not vid or not vid.get('videoId'):
                        continue
                    mode = 'REPLACE' if page == 1 else 'INSERT OR IGNORE'
                    self.conn.execute(mode + ' INTO scoped_history VALUES (?, ?, ?, ?)',
                                      (profile, vid['videoId'], json.dumps(vid), base_time - i))
        except sqlite3.Error as error:
            self.logger.error('HISTORY SYNC ERROR: ' + type(error).__name__)

    def get_history(self, limit=20, offset=0):
        profile = self._history_profile()
        try:
            with self._connection_lock:
                rows = self.conn.execute("SELECT data FROM scoped_history WHERE profile = ? ORDER BY added_at DESC LIMIT ? OFFSET ?", (profile, limit, offset)).fetchall()
            return [json.loads(row[0]) for row in rows]
        except sqlite3.Error:
            return []


db = TubeDatabase()
