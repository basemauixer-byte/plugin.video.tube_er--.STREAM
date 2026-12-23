# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: feed.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################


from invidious.persistence import (
    IVFeedChannels
)

from invidious.utils import (
    show_notification,
    confirm
)

from nuttig import (
    containerRefresh,
    localizedString
)

from time import (
    time
)

from .backend import scoped_public as public, read_backend





# ------------------------------------------------------------------------------
# IVFeed


class IVFeed(object):

    def __init__(self, logger, instance, timeout=1800):
        self.logger = logger.getLogger(component="feed")
        self.__instance__ = instance
        self.__channels__ = IVFeedChannels()
        self.__timeout__ = timeout
        self.__last__ = time()
        self.__keys__ = None
        self.__videos__ = []

    def __setup__(self):
        self._profile = read_backend().namespace
        self.__keys__ = None
        self.__channels__ = IVFeedChannels()
        self.__videos__ = []

    def __stop__(self):
        self.__instance__ = None
        self.logger.info("stopped")

    # --------------------------------------------------------------------------

    def __invalid__(self, keys):
        return (self.__keys__ != keys)

    def __expired__(self):
        return ((time() - self.__last__) > self.__timeout__)

    def invalid(self):
        if (invalid := self.__invalid__(keys := set(self.__channels__.keys()))):
            self.__keys__ = keys
        if (invalid or self.__expired__()):
            return self.__keys__

    def update(self, videos):
        self.__videos__ = sorted(
            videos, key=lambda x: x["published"], reverse=True
        )
        self.__last__ = time()

    def page(self, limit, page):
        limit, page = max(1, int(limit)), max(1, int(page))
        start = limit * (page - 1)
        end = start + limit
        return (self.__videos__[start:end],
                {'page': page + 1} if end < len(self.__videos__) else None)

    # feed ---------------------------------------------------------------------

    @public
    def feed(self, limit, page=1):
        if self.__instance__.backendInfo()['type'] == 'tubehaus':
            return self.__instance__.serverFeed(limit, page)
        # Widgets may open page > 1 directly, including after a service restart.
        if (keys := self.invalid()) is not None:
            self.update(self.__instance__.__feeds__(keys))
        return self.page(limit, page)

    # channels -----------------------------------------------------------------

    @public
    def channels(self):
        if self.__instance__.backendInfo()['type'] == 'tubehaus':
            from invidious.extract import IVChannel
            rows, _, _ = self.__instance__.subscriptions()
            return [IVChannel(row) for row in rows] if rows is not None else None
        return list(self.__instance__.__channels__(self.__channels__.keys()))


    @public
    def addChannel(self, key, value, expected_profile=None):
        selected = read_backend()
        if expected_profile is not None and selected.request_token != expected_profile:
            return False
        if selected.kind == 'tubehaus':
            return self.__instance__.serverSubscribe(key, value, True,
                                                     expected_profile=selected.request_token)
        if self._profile != selected.namespace:
            return False
        self.__channels__.add(key, value)
        show_notification(localizedString(90002).format(value), time=2000)

    @public
    def removeChannel(self, key):
        if self.__instance__.backendInfo()['type'] == 'tubehaus':
            return self.__instance__.serverSubscribe(key, on=False)
        self.__channels__.remove(key)
        containerRefresh()

    @public
    def clearChannels(self):
        if self.__instance__.backendInfo()['type'] == 'tubehaus':
            # Bulk deletion of server subscriptions is deliberately not a local-feed action.
            return False
        if confirm():
            self.__channels__.clear()
            containerRefresh()

