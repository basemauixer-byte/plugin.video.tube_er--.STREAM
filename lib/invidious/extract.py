# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: extract.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import xbmcaddon
from .resource_proxy import media_url
from .artwork import select_thumbnail, select_video_artwork, thumbnail_selection


from datetime import (
    date, datetime, timezone
)

from nuttig import (
    localizedString
)

from time import (
    time
)





def get_high_res_setting():
    val = xbmcaddon.Addon("plugin.video.tube_er").getSetting("interface.high_res_art")
    return val.lower() == "true" if val else True


# --- Níže u class IVPlaylists a IVResults stejná úprava :
#     val = xbmcaddon.Addon("plugin.video.tube_er").getSetting("features.hide_mixes")
#     hide_mixes = (val.lower() == "true") if val else True


def __date__(datestamp):
    if isinstance(datestamp, int): return date.fromtimestamp(datestamp)
    return datestamp

def publication_date(value):
    """Return a Kodi-compatible ISO date, or None for missing or invalid data."""
    try:
        if type(value) is int and value > 0:
            parsed = datetime.fromtimestamp(value, timezone.utc).date()
        elif isinstance(value, str):
            parsed = date.fromisoformat(value)
        else:
            return None
        # YouTube launched in 2005. Earlier epochs are missing/invalid metadata.
        if parsed.year >= 2005:
            return parsed.isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def __url__(url):
    if url is None: return None
    return media_url(f"https:{url}" if url.startswith("//") else url)

class Thumbnails(object):
    def __new__(cls, thumbnails=None): return super(Thumbnails, cls).__new__(cls) if thumbnails else None
    def __getattribute__(self, name): return __url__(super(Thumbnails, self).__getattribute__(name))

class Dict(dict):
    def __new__(cls, item, *args, **kwargs):
        return super().__new__(cls) if item is not None else None

class VideoThumbnails(Thumbnails):
    def __init__(self, thumbnails):
        if not thumbnails: return
        if isinstance(thumbnails[0], list): thumbnails = thumbnails[0]
        for thumbnail in thumbnails:
            if isinstance(thumbnail, list): thumbnail = thumbnail[0]
            if "quality" in thumbnail and "url" in thumbnail:
                setattr(self, thumbnail["quality"], thumbnail["url"])

class IVVideo(Dict):
    def __init__(self, item, expires=1800, *, artwork=None):
        duration = -1 if (live := item.get("liveNow", False)) else item.get("lengthSeconds", -1)
        manifestType = "hls"
        mimeType = None
        if ((not live) or (not (url := item.get("hlsUrl")))):
            url = item.get("dashUrl")
            manifestType = "mpd"
            mimeType = "application/dash+xml"

        if artwork is None:
            artwork = select_video_artwork(item.get("videoThumbnails"))
        artwork = {role: __url__(url) for role, url in artwork.items()}

        published, publishedText = publication_date(item.get("published")), item.get("publishedText")
        if published:
            publishedText = f"{publishedText} ({published})" if publishedText else published
        if publishedText: publishedText = localizedString(50101).format(publishedText)

        views, viewsText = item.get("viewCount", 0), item.get("viewCountText")
        if not viewsText and views: viewsText = localizedString(50102).format(views)

        likes, likesText = item.get("likeCount", 0), item.get("likeCountText")
        if not likesText and likes: likesText = localizedString(50103).format(likes)

        super(IVVideo, self).__init__(
            type="video", videoId=item.get("videoId"), playlistVideoId=item.get("playlistVideoId"),
            index=item.get("index"), indexId=item.get("indexId"), title=item.get("title"),
            description=(item.get("description") or None), channelId=item.get("authorId"), channel=item.get("author"),
            duration=duration, live=live, url=url, manifestType=manifestType, mimeType=mimeType,
            thumbnail=artwork.get("thumb"), videoArtwork=artwork, published=published, publishedText=publishedText, views=views,
            viewsText=viewsText, likes=likes, likesText=likesText, language=item.get("language"),
            headers=item.get("http_headers", {})
        )
        self.__expires__ = (int(time()) + expires)

class IVVideos(list):
    @thumbnail_selection()
    def __init__(self, videos):
        super(IVVideos, self).__init__(IVVideo(video) for video in videos if video and video.get("videoId"))

class YtDlpVideo(Dict):
    def __init__(self, item):
        published = publication_date(item.get("timestamp"))
        publishedText = localizedString(50101).format(published) if published else None
        viewsText = localizedString(50102).format(views) if ((views := item.get("view_count")) is not None) else None
        likesText = localizedString(50103).format(likes) if ((likes := item.get("like_count")) is not None) else None

        artwork = {role: __url__(url) for role, url in
                   select_video_artwork([item.get("thumbnails"), item.get("thumbnail")]).items()}

        super(YtDlpVideo, self).__init__(
            type="video", videoId=item.get("video_id"), title=item.get("title"),
            description=(item.get("description") or None), channelId=item.get("channel_id"), channel=item.get("channel"),
            duration=item.get("duration"), live=item.get("is_live"), url=item.get("url"),
            manifestType=item.get("manifestType"), mimeType=item.get("mimeType"),
            thumbnail=artwork.get("thumb"), videoArtwork=artwork,
            published=published, publishedText=publishedText, views=views, viewsText=viewsText,
            likes=likes, likesText=likesText, language=item.get("language"),
            subtitles=item.get("subtitles", {}), automatic_captions=item.get("automatic_captions", {}),
            headers=item.get("http_headers") or {}
        )

class IVPlaylist(Dict):
    def __init__(self, item, expires=1800):
        thumbnail = __url__(select_thumbnail(item.get("playlistThumbnail")))
        views, viewsText = item.get("viewCount", 0), item.get("viewCountText")
        if not viewsText and views: viewsText = localizedString(50102).format(views)
        videos, videosText = item.get("videoCount", 0), item.get("videoCountText")
        if not videosText and videos: videosText = localizedString(50301).format(videos)
        updated, updatedText = item.get("updated", 0), item.get("updatedText")
        if updated:
            updated = f"{__date__(updated)}"
            updatedText = f"{updatedText} ({updated})" if updatedText else updated
        if updatedText: updatedText = localizedString(50302).format(updatedText)

        super(IVPlaylist, self).__init__(
            type="playlist", playlistId=item.get("playlistId"), title=item.get("title"),
            description=(item.get("description") or None), channelId=item.get("authorId"),
            channel=item.get("author"), thumbnail=thumbnail, views=views, viewsText=viewsText,
            videos=videos, videosText=videosText, updated=updated, updatedText=updatedText
        )
        self.__expires__ = (int(time()) + expires)

class IVPlaylists(list):
    @thumbnail_selection()
    def __init__(self, playlists):
        try:
            hide_mixes = xbmcaddon.Addon("plugin.video.tube_er").getSetting("features.hide_mixes") == "true"
        except: hide_mixes = True
        super(IVPlaylists, self).__init__(
            IVPlaylist(playlist) for playlist in playlists
            if playlist and playlist.get("playlistId") and not (hide_mixes and playlist.get("playlistId", "").startswith("RD"))
        )

class ChannelThumbnails(Thumbnails):
    def __init__(self, thumbnails):
        if not thumbnails: return
        for thumbnail in thumbnails:
            if "height" in thumbnail and "url" in thumbnail:
                setattr(self, str(thumbnail["height"]), thumbnail["url"])

class IVChannel(Dict):
    __tabs__ = {"playlists": {"title": 31100}, "streams": {"title": 31200}, "shorts": {"title": 31300}}
    def __init__(self, item, expires=1800):
        thumbnail = __url__(select_thumbnail(item.get("authorThumbnails")))
        subscribers, subscribersText = item.get("subCount", 0), item.get("subCountText")
        if not subscribersText and subscribers: subscribersText = localizedString(50201).format(subscribers)
        super(IVChannel, self).__init__(
            type="channel", channelId=item.get("authorId"), channel=item.get("author"),
            description=(item.get("description") or None), thumbnail=thumbnail,
            subscribers=subscribers, subscribersText=subscribersText,
            tabs=[dict(tab, action=action, properties={"SpecialSort": "top"}) for action, tab in self.__tabs__.items() if action in item.get("tabs", [])]
        )
        self.__expires__ = (int(time()) + expires)

class IVChannels(list):
    @thumbnail_selection()
    def __init__(self, channels):
        super().__init__(IVChannel(channel) for channel in channels)

class IVComment(Dict):
    def __init__(self, item): super(IVComment, self).__init__(author=item.get("author"), publishedText=item.get("publishedText"), content=item.get("content"))

class IVComments(list):
    def __init__(self, comments): super(IVComments, self).__init__(IVComment(comment) for comment in comments if comment)

class IVResults(list):
    __types__ = {"video": IVVideo, "channel": IVChannel, "playlist": IVPlaylist}
    @thumbnail_selection()
    def __init__(self, items):
        # Pagination belongs to the provider page, before local visibility filters.
        self.source_count = len(items)
        try:
            hide_mixes = xbmcaddon.Addon("plugin.video.tube_er").getSetting("features.hide_mixes") == "true"
        except: hide_mixes = True
        super(IVResults, self).__init__(
            self.__types__[item["type"]](item) for item in items
            if item and item.get("type") in self.__types__ and not (hide_mixes and item["type"] == "playlist" and item.get("playlistId", "").startswith("RD"))
        )
