# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: search.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import xbmcaddon


from invidious.persistence import (
    IVSearchHistory
)

from invidious.utils import (
    show_notification,
    confirm
)

from collections import (
    OrderedDict,
    deque
)

from nuttig import (
    containerRefresh,
    localizedString,
    selectDialog,
    inputDialog
)

from .backend import scoped_public as public, read_backend





queryType = OrderedDict(
    (
        (None, 42230),
        ("all", 42211),
        ("video", 42212),
        ("channel", 42213),
        ("playlist", 42214),
        ("movie", 42215),
        ("show", 42216)
    )
)

querySort = OrderedDict(
    (
        (None, 42230),
        ("relevance", 42221),
        ("date", 42222),
        ("views", 42223),
        ("rating", 42224)
    )
)

class IVSearch(object):

    def __init__(self, logger, instance):
        self.logger = logger.getLogger(component="search")
        self.__instance__ = instance
        self.__queries__ = IVSearchHistory()
        # Only the latest query is needed when Kodi revisits the search prompt.
        # Pages/results and saved history have their own independent lifecycles.
        self.__cache__ = deque(maxlen=1)

    def __q_setup__(self, setting, ordered, label):
        val_str = xbmcaddon.Addon("plugin.video.tube_er").getSetting(setting[0])
        try: val = int(float(val_str)) if val_str else 0
        except: val = 0

        keys = list(ordered)
        q_setting = keys[val] if 0 <= val < len(keys) else keys[1]
        self.logger.info(
            f"{localizedString(label)} : {localizedString(ordered[q_setting])}"
        )
        return q_setting

    def __setup__(self):
        self._profile = read_backend().namespace
        self.__queries__ = IVSearchHistory()
        self.__cache__.clear()
        val_hist = xbmcaddon.Addon("plugin.video.tube_er").getSetting("search.history")
        history = (val_hist.lower() == "true") if val_hist else True

        if (not history) and self.__queries__:
            self.__queries__.clear()
            show_notification(localizedString(90003), time=2000)

        self.__history__ = history
        self.logger.info(f"{localizedString(42110)}: {self.__history__}")
        self.__q_type__ = self.__q_setup__(("query.type", int), queryType, 42210)
        self.__q_sort__ = self.__q_setup__(("query.sort", int), querySort, 42220)

    def __stop__(self):
        self.__instance__ = None
        self.logger.info("stopped")

    def __q_select__(self, key, ordered, heading):
        keys = [key for key in ordered.keys() if key]
        index = selectDialog(
            [localizedString(ordered[key]) for key in keys],
            heading=heading,
            preselect=keys.index(key)
        )
        return key if index < 0 else keys[index]

    def q_type(self, type="all"):
        return self.__q_select__(type, queryType, 42210)

    def q_sort(self, sort="relevance"):
        return self.__q_select__(sort, querySort, 42220)

    @public
    def query(self, **query):
        try:
            query = self.__cache__.pop()
        except IndexError:
            if (q := inputDialog(heading=137)):
                query = {
                    "q": q,
                    "type": self.__q_type__ or self.q_type(),
                    "sort": self.__q_sort__ or self.q_sort()
                }
                if self.__history__:
                    self.__queries__.record(query)
        return query

    @public
    def history(self):
        self.__cache__.clear()
        return list(reversed(self.__queries__.values()))

    @public
    def search(self, query, limit=20):
        pending = dict(query)
        pending.pop('refresh', None)
        self.__cache__.append(pending)
        limit = int(query.get("limit", limit))

        if self.__history__ and "q" in query:
            if query["q"] in self.__queries__:
                self.__queries__.move_to_end(query["q"])
            else:
                self.__queries__.record({
                    "q": query["q"],
                    "type": query.get("type", self.__q_type__ or "all"),
                    "sort": query.get("sort", self.__q_sort__ or "relevance")
                })

        items = self.__instance__.search(query)
        if items is None:
            return None, None
        return (
            items,
            {"page": (int(query.get("page", 1)) + 1)}
            if getattr(items, 'source_count', len(items)) > 0 else None
        )

    @public
    def updateQueryType(self, q):
        _query_ = self.__queries__[q]
        _type_ = _query_["type"]
        if ((type := self.q_type(type=_type_)) != _type_):
            _query_["type"] = type
            self.__queries__.record(_query_)
            containerRefresh()

    @public
    def updateQuerySort(self, q):
        _query_ = self.__queries__[q]
        _sort_ = _query_["sort"]
        if ((sort := self.q_sort(sort=_sort_)) != _sort_):
            _query_["sort"] = sort
            self.__queries__.record(_query_)
            containerRefresh()

    @public
    def removeQuery(self, q):
        self.__queries__.remove(q)
        containerRefresh()

    @public
    def clearHistory(self):
        if confirm():
            self.__queries__.clear()
            containerRefresh()
