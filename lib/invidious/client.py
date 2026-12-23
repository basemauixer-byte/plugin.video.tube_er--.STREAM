# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: client.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################


import json

from invidious.persistence import (
    IVNavigationHistory
)

from invidious.extract import (
    IVChannel,
    IVChannels
)
from invidious.backend import read_backend

from invidious.items import (
    Channels,
    FeedChannels,
    Folder,
    Playlists,
    Queries,
    Results,
    Folders,
    Videos,
    Video
)

from functools import (
    wraps
)

from nuttig import (
    addonIsEnabled, localizedString
)

from iapc import (
    Client
)





class VideoUnavailableError(Exception):

    """
    VIDEO :: UNAVAILABLE
    -- Exception raised when a video is not available.
    """

    def __init__(self, message="Video not available"):
        self.message = message
        super().__init__(self.message)


# Instance ---------------------------------------------------------------------


def instance(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        if (
            self.__client__.instance.instance() or
            (
                self.__client__.instance.selectInstance() and
                self.__client__.instance.instance()
            )
        ):
            return func(self, *args, **kwargs)
    return wrapper


# ------------------------------------------------------------------------------
# IVClient


class IVClient(object):

    def __init__(self, logger):
        self.logger = logger.getLogger(component="client")
        self.__client__ = Client()
        self.__history__ = IVNavigationHistory()


    # Video --------------------------------------------------------------------


    @instance
    def video(self, sb=False, **kwargs):
        if (video := self.__client__.instance.video(**kwargs)):
            item = Video(video).makeItem(video["url"])
            if item and (metadata := video.get('history_metadata')):
                # Only bounded, public history fields cross the Kodi player boundary.
                fields = {key: value[:300] if isinstance(value, str) else value
                          for key, value in metadata.items()
                          if isinstance(value, (str, int, bool))}
                item.getVideoInfoTag().setUniqueID(json.dumps(fields, separators=(',', ':')), 'tubeer.history')
            if (item and sb and addonIsEnabled("service.sponsorblock")):
                item.setProperty("SB:videoID", video["videoId"])
            return (
                (item, video["manifestType"]),
                {
                    "mimeType": video["mimeType"], 
                    "language": video.get("language"),
                    "headers": video.get("headers", {})
                }
            )
        raise VideoUnavailableError(f"Video not available for kwargs={kwargs}")


    # Channel ------------------------------------------------------------------


    @instance
    def tabs(self, **kwargs):
        if (tabs := self.__client__.instance.tabs(**kwargs)):
            return Folders(tabs, **kwargs)


    @instance
    def tab(self, key, **kwargs):

        # --- OPRAVA : Speciální přesměrování pro taby playlistů  ( aby nebyly brány jako videa a šlo je otevírat )

        if key == "playlists":
            items, next_page, category = self.__client__.instance.playlists(**kwargs)
            if items is not None:
                previous = self.__history__.continuation(
                    key, kwargs.get("continuation")
                )
                return Playlists(
                    items, next=next_page, category=category, previous=previous
                )
        else:
            items, next_page, category = self.__client__.instance.tab(key, **kwargs)
            if items is not None:
                previous = self.__history__.continuation(
                    key, kwargs.get("continuation")
                )
                return Videos(
                    items, next=next_page, category=category, previous=previous
                )


    # Playlist -----------------------------------------------------------------


    @instance
    def playlist(self, **kwargs):
        items, next, category = self.__client__.instance.playlist(**kwargs)
        if items is not None:
            previous = self.__history__.index("playlist", kwargs.get("index", 0))
            return Videos(
                items, next=next, category=category, previous=previous
            )


    @instance
    def user_playlists(self, **kwargs):
        selected = read_backend()
        items, next, category = self.__client__.instance.user_playlists(**kwargs)
        if items is not None and read_backend() == selected:
            previous = self.__history__.continuation(
                "user_playlists", kwargs.get("continuation")
            )
            result = Playlists(
                items, next=next, category=category, previous=previous
            )
            return result if read_backend() == selected else None


    @instance
    def subscriptions(self, **kwargs):
        selected = read_backend()
        ungrouped = selected.kind == 'tubehaus' and kwargs.pop('subgroup', '') == 'ungrouped'
        items, next, category = self.__client__.instance.subscriptions(**kwargs)
        if ungrouped and items is not None:
            items = [row for row in items if not row.get('grouped')]
            category = localizedString(56294)
        if items is not None and read_backend() == selected:
            try:
                processed_items = IVChannels(items)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError) as error:
                if read_backend() == selected:
                    self.logger.warning(f'SUBSCRIPTIONS RESPONSE INVALID ({type(error).__name__})')
                return None
            if read_backend() != selected:
                return None
            previous = self.__history__.continuation(
                "subscriptions", kwargs.get("continuation")
            )
            channel_items = FeedChannels if selected.kind == 'tubehaus' else Channels
            result = channel_items(
                processed_items, next=next, category=category, previous=previous
            )
            if (selected.kind == 'tubehaus' and not ungrouped and not kwargs.get('continuation')
                    and str(kwargs.get('widgets', '')).lower() != 'true'):
                result.insert(0, Folder({'title': localizedString(56294), 'action': 'subscriptions',
                                         'kwargs': {'subgroup': 'ungrouped'}}))
            return result if read_backend() == selected else None


    @instance
    def watch_history(self, **kwargs):
        items, next_page, category = self.__client__.instance.watch_history(**kwargs)
        if items is not None:
            # Převede JSON list ze serveru na objekty Video pro Kodi
            page = max(1, int(kwargs.get('page', 1)))
            return Videos(items, next=next_page, previous={'page': page - 1} if page > 1 else None, category=category)


    # HOME ---------------------------------------------------------------------


    @instance
    def home(self):
        return Folders(self.__client__.folders())


    # Feed ---------------------------------------------------------------------


    @instance
    def feed(self, limit=29, **kwargs):
        items, next = self.__client__.feed.feed(limit, **kwargs)
        if items is not None:
            previous = self.__history__.page("feed", kwargs.get("page", 1))
            return Videos(items, next=next, previous=previous)


    @instance
    def channels(self):
        return FeedChannels(self.__client__.feed.channels())


    # Popular ------------------------------------------------------------------


    @instance
    def popular(self, **kwargs):
        if (videos := self.__client__.instance.popular(**kwargs)) is not None:
            return Videos(videos, **kwargs)


    # Trending -----------------------------------------------------------------


    @instance
    def trending(self, folders=False, **kwargs):
        if folders:
            return Folders(self.__client__.folders("trending"))
        if (videos := self.__client__.instance.trending(**kwargs)) is not None:
            return Videos(videos, **kwargs)


    # Search -------------------------------------------------------------------

    @instance
    def channel_search(self, channelId, q, page=1, channel='', refresh=False):
        items, next_page = self.__client__.instance.channelSearch(channelId, q, page=page, refresh=refresh)
        if items is not None:
            return Results(items, next=next_page, previous={'page': int(page) - 1} if int(page) > 1 else None,
                           category=f'{channel or channelId}: {q}')


    def query(self):
        return self.__client__.search.query()


    def history(self):
        return Queries(self.__client__.search.history())


    @instance
    def search(self, query):
        items, next = self.__client__.search.search(query)
        if items is None:
            return None
        previous = self.__history__.page("search", query["page"])
        return Results(
            items, next=next, previous=previous, category=query["q"]
        )


    def rawSearch(self, *args, **kwargs):
        return self.__client__.instance.rawSearch(*args, **kwargs)

    def resourceUrls(self, urls, **kwargs):
        return self.__client__.instance.resourceUrls(urls, **kwargs)

    def resumeVideos(self, limit, **kwargs):
        return self.__client__.instance.resumeVideos(limit, **kwargs)

    def homeRecommendations(self, limit, **kwargs):
        return self.__client__.instance.homeRecommendations(limit, **kwargs)

    def connectAudio(self, videoId):
        return self.__client__.instance.connectAudio(videoId)

    def rawVideo(self, *args, **kwargs):
        return self.__client__.instance.rawVideo(*args, **kwargs)

    def rawChannelVideos(self, **kwargs):
        return self.__client__.instance.tab('videos', **kwargs)

    def rawPlaylist(self, *args, **kwargs):
        return self.__client__.instance.rawPlaylist(*args, **kwargs)

    def recordWatch(self, *args, **kwargs):
        return self.__client__.instance.recordWatch(*args, **kwargs)
