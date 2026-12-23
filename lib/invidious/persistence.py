# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: persistence.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import json
import shutil
import pathlib

import xbmcaddon
from .backend import claim_legacy_profile, read_backend
from .data_paths import migrate_once, profile_state_path


from collections import (
    OrderedDict
)

from nuttig import (
    getAddonProfile,
    Persistent,
    dumpObject,
    loadObject,
    Logger,
    save
)

from time import (
    time
)





class BackendPersistent(Persistent):
    """Keep legacy files intact and adopt them only into the first Invidious profile."""
    def __init__(self, *args, **kwargs):
        legacy = self.__path__
        backend = read_backend()
        scoped = legacy.with_name(legacy.stem + '.' + backend.namespace + legacy.suffix)
        self.__path__ = profile_state_path(getAddonProfile(), scoped.name)
        self.__path__.parent.mkdir(parents=True, exist_ok=True)

        def copy_json(source, target):
            dumpObject(loadObject(source), target)

        migrate_once(scoped, self.__path__, copy_json)
        if backend.kind == 'invidious' and legacy.exists() and not self.__path__.exists():
            marker = legacy.with_suffix('.legacy-profile')
            if claim_legacy_profile(marker, backend.namespace):
                migrate_once(legacy, self.__path__, copy_json)
        super().__init__(*args, **kwargs)


class IVNavigationHistory(BackendPersistent, dict):
    def __missing__(self, action):
        self[action] = list()
        return self[action]

    def __push__(self, action, key, value):
        if ((item := {key: value}) in self[action]):
            self[action] = self[action][:self[action].index(item)]
        try:
            return self[action][-1]
        except IndexError:
            return None
        finally:
            self[action].append(item)

    def _record(self, action, key, value, *, reset=False):
        previous = list(self.get(action, []))
        if reset:
            self[action] = []
        elif key in ('index', 'page'):
            minimum = 0 if key == 'index' else 1
            self[action] = [{key: max(minimum, int(item[key]))} for item in previous]
        result = self.__push__(action, key, value)
        if self[action] != previous:
            self.__save__()
        return result

    def index(self, action, index):
        index = max(0, int(index))
        return self._record(action, "index", index, reset=index == 0)

    def page(self, action, page):
        page = max(1, int(page))
        return self._record(action, "page", page, reset=page == 1)

    def continuation(self, action, continuation):
        return self._record(action, "continuation", continuation or None, reset=not continuation)

    def clear(self):
        if self:
            super(IVNavigationHistory, self).clear()
            self.__save__()


class IVSearchHistory(BackendPersistent, OrderedDict):
    def __init__(self, *args, **kwargs):
        old = migrate("SEARCH-HISTORY.json") if read_backend().kind == "invidious" else None
        super(IVSearchHistory, self).__init__(*args, **kwargs)
        if old:
            for k, v in old.items():
                for q in v.values():
                    if ((qsort := q["sort_by"]) == "upload_date"):
                        qsort = "date"
                    elif (qsort == "view_count"):
                        qsort = "views"
                    self.record({
                        "q": q["query"],
                        "type": q["type"],
                        "sort": qsort
                    })

    @save
    def record(self, query):
        self[(q := query["q"])] = query
        super(IVSearchHistory, self).move_to_end(q)

    @save
    def remove(self, q):
        if q in self:
            del self[q]

    @save
    def clear(self):
        super(IVSearchHistory, self).clear()

    def move_to_end(self, q):
        if q in self and q != next(reversed(self)):
            super(IVSearchHistory, self).move_to_end(q)
            self.__save__()


class IVFeedChannels(BackendPersistent, OrderedDict):
    def __init__(self, *args, **kwargs):
        old = migrate("CHANNEL-FEEDS.json") if read_backend().kind == "invidious" else None
        super(IVFeedChannels, self).__init__(*args, **kwargs)
        if old:
            for k, v in old.items():
                self.add(k, v)

    @save
    def add(self, key, value):
        self[key] = value

    @save
    def remove(self, key):
        if key in self:
            del self[key]

    @save
    def clear(self):
        super(IVFeedChannels, self).clear()


def migrate(name):
    old = None
    if (
        ((path := pathlib.Path(getAddonProfile(), name)).exists()) and
        (not (backup := path.with_name(f"{path.name}.bak")).exists())
    ):
        logger = Logger()
        logger.info(f"INFO  ::  MIGRATING PATH  [ {path} ]")
        logger.info(f"INFO  ::  BACKUP  [ {backup} ]")
        try:
            shutil.copyfile(path, backup)
            with open(path, "r") as f:
                old = json.load(f)
        except Exception as err:
            logger.error(f"ERROR  ::  FAILED TO MIGRATE  [ {err} ]")
        else:
            path.unlink()
    return old


class IVPlaylistPersistence(BackendPersistent, OrderedDict):
    def __init__(self, *args, **kwargs):
        super(IVPlaylistPersistence, self).__init__(*args, **kwargs)
        self.logger = Logger()

    def _bounded_setting(self, key, default, minimum, maximum):
        value = xbmcaddon.Addon("plugin.video.tube_er").getSetting(key)
        try:
            return max(minimum, min(maximum, int(float(value)))) if value else default
        except (ValueError, TypeError, OverflowError):
            return default

    def _prune_expired(self, *, persist=True):
        value = xbmcaddon.Addon("plugin.video.tube_er").getSetting("playlist.cache.enabled")
        if value and value.lower() != "true":
            return False
        max_age = self._bounded_setting("playlist.cache.duration", 1, 1, 168) * 3600
        now = int(time())
        expired = [name for name, data in self.items() if now - data.get("timestamp", 0) > max_age]
        for name in expired:
            del self[name]
        if expired and persist:
            self.__save__()
        return True

    def save_playlist(self, name, videos):
        val_en = xbmcaddon.Addon("plugin.video.tube_er").getSetting("playlist.cache.enabled")
        enabled = (val_en.lower() == "true") if val_en else True

        if not enabled: return

        self._prune_expired(persist=False)
        max_playlists = self._bounded_setting("playlist.cache.max", 20, 1, 50)

        while len(self) + (name not in self) > max_playlists:
            oldest = min(
                ((key, value) for key, value in self.items() if key != name),
                key=lambda x: x[1].get("timestamp", 0)
            )
            self.logger.info(f"INFO  ::  REMOVING OLDEST PLAYLIST  [ {oldest[0]} ]")
            del self[oldest[0]]

        self[name] = {
            "videos": videos,
            "timestamp": int(time()),
            "count": len(videos)
        }
        self.__save__()
        self.logger.info(f"INFO  ::  SAVED PLAYLIST  [ {name}  |  VIDEOS : {len(videos)} ]")

    def get_playlist(self, name):
        if not self._prune_expired() or name not in self:
            return None

        data = self[name]
        self.logger.info(f"INFO  ::  PLAYLIST CACHE  -HIT-  [ {name} ]")
        return data.get("videos")

    def get_all_playlists(self):
        return list(self.keys()) if self._prune_expired() else []

    @save
    def remove(self, name):
        if name in self:
            del self[name]
            self.logger.info(f"INFO  ::  REMOVED PLAYLIST  [ {name} ]")

    @save
    def clear(self):
        super(IVPlaylistPersistence, self).clear()
        self.logger.info(f"INFO  ::  CLEARED ALL PLAYLISTS !")
