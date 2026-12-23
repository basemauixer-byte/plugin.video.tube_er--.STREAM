# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module: cache.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import time

import xbmcaddon
from .backend import read_backend
from .resource_proxy import original_data


from invidious.database import (
    db
)





class IVCache(dict):
    @staticmethod
    def _ttl_seconds(value):
        # Match the existing integer-hour setting, including old "24.0" values.
        try:
            hours = max(1, min(168, int(float(value)))) if value else 24
        except (ValueError, TypeError, OverflowError):
            hours = 24
        return hours * 3600

    def __init__(self, *args, backend=None, **kwargs):
        # Service-owned caches stay with the immutable profile that created them.
        # The default keeps the original dynamic behavior for unbound callers.
        self.__backend__ = backend
        val = xbmcaddon.Addon("plugin.video.tube_er").getSetting("cache.enabled")
        self.__enabled__ = (val.lower() == "true") if val else True

    def get(self, key):
        if self.__enabled__:
            backend = self.__backend__ or read_backend()
            if self.__backend__ is None or read_backend() == backend:
                value = db.get_cache(backend.namespace + ":" + key)
                if self.__backend__ is None or read_backend() == backend:
                    return value
        return None

    def set(self, key, data, custom_ttl=None):
        if self.__enabled__:
            backend = self.__backend__ or read_backend()
            if self.__backend__ is not None and read_backend() != backend:
                return
            ttl = custom_ttl
            if ttl is None:
                ttl = self._ttl_seconds(xbmcaddon.Addon("plugin.video.tube_er").getSetting("cache.ttl.general"))
            data = original_data(data)
            if self.__backend__ is None or read_backend() == backend:
                db.set_cache(backend.namespace + ":" + key, data, ttl)

    def clear(self, prefix=""):
        backend = self.__backend__ or read_backend()
        if self.__backend__ is None or read_backend() == backend:
            db.clear_cache(prefix=backend.namespace + ":" + prefix)


class IVHistoryCache(dict):
    def __init__(self, *args, **kwargs): pass
    def get(self, key="history_data"): return None
    def set(self, data, key="history_data"): pass
    def clear(self): pass


class IVMemoryCache(dict):
    def __init__(self, *args, **kwargs):
        super(IVMemoryCache, self).__init__(*args, **kwargs)
        val = xbmcaddon.Addon("plugin.video.tube_er").getSetting("cache.enabled")
        self.__enabled__ = (val.lower() == "true") if val else True
        ttl_str = xbmcaddon.Addon("plugin.video.tube_er").getSetting("cache.ttl.general")
        self.__expires__ = IVCache._ttl_seconds(ttl_str)

    def get(self, key, *, max_age=None):
        if self.__enabled__:
            scoped_key = read_backend().namespace + ":" + key
            value = super(IVMemoryCache, self).get(scoped_key)
            if value:
                now = time.time()
                saved_at = value.get("__saved_at__")
                fresh = (max_age is None or (type(saved_at) in (int, float)
                         and 0 <= now - saved_at < max_age))
                if fresh and ("__expires__" not in value or now < value["__expires__"]):
                    return value.get("data")
                self.pop(scoped_key, None)
        return None

    def set(self, key, data, *, ttl=None):
        if self.__enabled__:
            scoped_key = read_backend().namespace + ":" + key
            lifetime = self.__expires__ if ttl is None else ttl
            if lifetime <= 0:
                self.pop(scoped_key, None)
                return
            now = time.time()
            self[scoped_key] = {"data": data, "__saved_at__": now,
                               "__expires__": int(now) + lifetime}

    def clear(self):
        super(IVMemoryCache, self).clear()
