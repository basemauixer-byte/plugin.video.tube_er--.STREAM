# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: items.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import os
import sys

import xbmc
import xbmcvfs
import xbmcaddon
from .backend import is_tubehaus, liked_playlist_id, read_backend
from . import render_context
from .extract import publication_date
from .artwork import select_video_artwork
from .local_library import snapshot_command
from invidious.presentation import get_art, set_video_art, apply_channel_metadata
from .subtitle_listing import find_subtitle_files
from .subtitle_policy import subtitles_enabled


from invidious.search import (
    querySort,
    queryType
)

from nuttig.objects import (
    Object,
    List
)

from urllib.parse import (
    quote_plus,
    parse_qs,
    quote
)

from nuttig import (
    localizedString,
    maybeLocalize,
    getCondition,
    getAddonId,
    buildUrl,
    ListItem
)





def search_folder_label(title, *, channel=False):
    prefix = localizedString(41145 if channel else 41144)
    return f"{prefix}[B][UPPERCASE][COLOR orange]{title}[/COLOR][/UPPERCASE][/B]"


def download_audio_menu(url, **target):
    command = buildUrl(url, action='server_manage', op='download_audio', **target)
    return localizedString(51010), f'RunPlugin({command})'


def get_subs_settings():
    try:
        addon = xbmcaddon.Addon("plugin.video.tube_er")
        translate = addon.getSetting("subtitles.auto_translate")
        return (translate.lower() == "true" if translate else True,
                addon.getSetting("subtitles.target_lang") or "cs")
    except Exception:
        return True, "cs"

# Original per-module artwork map (replaced by verified shared paths):
# def get_dynamic_art(art_id, fallback_thumb=None, fallback_fanart=None):
#     base = "special://home/addons/plugin.video.tube_er/resources/icons/"
#
#     poster_id = "SEARCH" if art_id == "TUBE" else art_id
#     wide_id = "SEARCH" if art_id == "TUBE" else art_id
#     clearlogo_img = f"{base}CLEARLOGO--TUBE.webp" if art_id == "TUBE" else f"{base}CLEARLOGO--TUBE--{art_id}.webp"
#
#     thumb = fallback_thumb if fallback_thumb else f"{base}MAIN--{art_id}.webp"
#     fanart = fallback_fanart if fallback_fanart else (fallback_thumb if fallback_thumb else f"{base}FANART--DEVELOPMENT.webp")
#     landscape = fallback_fanart if fallback_fanart else (fallback_thumb if fallback_thumb else f"{base}WIDE--TUBE--{wide_id}.webp")
#     poster = fallback_thumb if fallback_thumb else f"{base}POSTER--TUBE--{poster_id}.webp"
#
#     return {
#         "icon": thumb,
#         "thumb": thumb,
#         "poster": poster,
#         "landscape": landscape,
#         "square": thumb,
#         "fanart": fanart,
#         "clearlogo": clearlogo_img,
#         "banner": f"{base}BANNER--TUBE.webp"
#     }

def get_dynamic_art(art_id, fallback_thumb=None, fallback_fanart=None):
    return get_art(art_id, fallback_thumb, fallback_fanart)

class Item(Object):
    __menus__ = []

    @staticmethod
    def tubehaus_account():
        selected = render_context.value('menu_backend', read_backend)
        return selected.kind == 'tubehaus' and bool(selected.username and selected.password)

    @classmethod
    def __condition__(cls, args, expected):
        if len(args) > 1:
            try:
                if args[0] == 'auth.enabled' and render_context.value('tubehaus', is_tubehaus):
                    return cls.tubehaus_account() == expected
                else:
                    val = render_context.value(('setting', args[0]),
                        lambda: xbmcaddon.Addon("plugin.video.tube_er").getSetting(args[0]))
                result = (val.lower() == "true") if val else False
            except:
                result = False
        else:
            result = getCondition(*args)
        return (result == expected)

    @classmethod
    def menus(cls, **kwargs):
        native = render_context.value('tubehaus', is_tubehaus)
        account = cls.tubehaus_account() if native else False
        playlist_id = str(kwargs.get('playlistId') or '')
        editable = playlist_id.startswith('HP' if native else 'IVPL')
        menus = [
            (maybeLocalize(label).format(**kwargs), action.format(addonId=getAddonId(), **{key: quote_plus(str(value)) for key, value in kwargs.items()}))
            for label, action, *conditions in cls.__menus__
            if ('{channelId}' not in action or kwargs.get('channelId'))
            and (label not in (60211, 60212) or editable)
            and (label != 60202 or not native or account)
            and (label != 60302 or not native)
            and all(cls.__condition__(*condition) for condition in conditions)
        ]
        return menus

    def __infos__(self, *args):
        for arg in args:
            if (attr := getattr(self, arg, None)): yield f"{attr}"

    @property
    def thumbnail(self): return self.get("thumbnail", getattr(self, "__thumbnail__", None))
    def labels(self, title, plot, **kwargs): return dict(video=dict(title=title, plot=plot, **kwargs))

class Items(List):
    __ctor__ = Item
    def __init__(self, items, previous=None, next=None, **kwargs):
        super(Items, self).__init__(items, **kwargs)
        self.previous = previous
        self.next = next

class Contents(Items):
    def __init__(self, items, **kwargs):
        super(Contents, self).__init__(items, content="videos", **kwargs)

class Folder(Item):
    @property
    def action(self): return self.get("action", self.type)
    @property
    def properties(self): return self.get("properties")
    @property
    def plot(self):
        if (plot := self.get("plot")): return maybeLocalize(plot)
    def getItem(self, url, **kwargs):
        title = maybeLocalize(self.title)
        try:
            art = self["art"]
        except KeyError:
            art = get_dynamic_art("TUBE")
        return ListItem(title, buildUrl(url, action=self.action, **dict(self.kwargs, **kwargs)), isFolder=True, properties=self.properties, infoLabels=self.labels(title, self.plot or title), **art)

class Folders(Items): __ctor__ = Folder

class Query(Item):
    __menus__ = [
        (46168, "Container.Update(plugin://{addonId}/?action=search&q={q}&type={query_type}&sort={query_sort}&refresh=true)"),
        (60101, "RunScript({addonId},updateQueryType,{q})"),
        (60102, "RunScript({addonId},updateQuerySort,{q})"),
        (60103, "RunScript({addonId},removeQuery,{q})"),
        (60104, "RunScript({addonId},clearHistory)")
    ]
    def getItem(self, url):
        li = ListItem(self.q, buildUrl(url, action="search", q=self.q, type=self.type, sort=self.sort), isFolder=True, infoLabels=self.labels(self.q, self.q), contextMenus=self.menus(q=self.q, query_type=self.type, query_sort=self.sort, _type_=localizedString(queryType[self.type]), _sort_=localizedString(querySort[self.sort])))
        li.setArt(get_dynamic_art("SEARCH"))
        return li

class Queries(Items): __ctor__ = Query

class Video(Item):
    __menus__ = [
        (43210, "RunScript({addonId},playFromYouTube,{videoId})", (("context.fromyoutube", bool), True), (("System.AddonIsEnabled(service.yt-dlp)",), True)),
        (43220, "RunScript({addonId},playWithYouTube,{videoId})", (("context.withyoutube", bool), True)),
        (60201, "RunScript({addonId},goToChannel,{channelId})"),
        (60202, "RunScript({addonId},addChannelToFeed,{channelId},{channel})"),
        (60203, "RunScript({addonId},likeVideo,{videoId})", (("auth.enabled", bool), True)),
        (60205, "RunScript({addonId},addVideoToPlaylistDialog,{videoId})", (("auth.enabled", bool), True)),
    ]

    @property
    def channelId(self): return self.get("channelId", "")
    @property
    def channel(self):
        return self.get("channel") or self.channelId or localizedString(60207)

    @classmethod
    def video_menus(cls, video_id, channel_id='', channel='', *, title='', playlist_id='',
                    history=False, resume=False, dislike=False):
        menus = cls.menus(videoId=video_id, channelId=channel_id, channel=channel or channel_id)
        if not channel_id and video_id:
            actions = [(60201, 'open')]
            if not render_context.value('tubehaus', is_tubehaus) or cls.tubehaus_account():
                actions.append((60202, 'follow'))
            for label, operation in actions:
                command = f"RunScript({getAddonId()},videoChannelAction,{operation},{quote_plus(video_id)})"
                menus.append((localizedString(label), command))
        if cls.tubehaus_account():
            url = 'plugin://' + getAddonId() + '/'
            menus.append(download_audio_menu(url, videoId=video_id, title=title))
            actions = [(49940, 'cast')]
            if playlist_id:
                actions.append((50035, 'cast_playlist'))
            if playlist_id != 'wl':
                actions.append((49936, 'watch_later'))
            if dislike and playlist_id != 'dislikes':
                actions.append((49937, 'dislike'))
            if history:
                actions.append((49970, 'remove_history'))
            if resume:
                actions.append((50036, 'remove_resume'))
            profile = render_context.value('menu_backend', read_backend).namespace
            if video_id:
                path = buildUrl(url, action='connect_manage', op='video_music', ns=profile,
                                id=video_id, title=str(title or '')[:300], artist=str(channel or '')[:200])
                menus.append((localizedString(56287), f'ActivateWindow(Music,"{path}",return)'))
            for label, op in actions:
                params = {'action': 'server_manage', 'op': 'cast' if op == 'cast_playlist' else op,
                          'videoId': video_id, 'profile': profile}
                if op == 'cast_playlist':
                    params['playlistId'] = playlist_id
                menus.append((localizedString(label), 'RunPlugin(' + buildUrl(url, **params) + ')'))
        return menus
    @property
    def live(self): return self.get("live", False)
    @property
    def title(self):
        title = self.get("title")
        if not isinstance(title, str) or not title.strip():
            title = str(self.get("videoId") or "")
        if self.live: return " ".join(("[COLOR red] ▷◁ [/COLOR]", title))
        return title
    @property
    def _infos_(self): return " • ".join(list(self.__infos__("viewsText", "likesText")))
    @property
    def infos(self): return "\n".join(list(self.__infos__("_infos_", "publishedText")))
    @property
    def plot(self): return "\n\n".join(self.__infos__("title", "channel", "infos", "description"))
    # --- Original duration passed float/None directly into Kodi's int-only binding:
    # @property
    # def duration(self): return self.get("duration", -1)
    @property
    def duration(self):
        try:
            return max(0, int(self.get('duration') or 0))
        except (TypeError, ValueError, OverflowError):
            return 0
    def labels(self, *args, **kwargs):
        if self.live: kwargs["playcount"] = 0
        return super(Video, self).labels(*args, **kwargs)

    def makeItem(self, path):
        try:
            val_view = render_context.value(('setting', 'view.content_type'),
                lambda: xbmcaddon.Addon("plugin.video.tube_er").getSetting("view.content_type"))
            val_auth = render_context.value(('setting', 'auth.enabled'),
                lambda: xbmcaddon.Addon("plugin.video.tube_er").getSetting("auth.enabled"))
        except:
            val_view = "videos"
            val_auth = "false"

        view_mode = val_view if val_view else "videos"
        media_type = "episode" if view_mode == "episodes" else "movie" if view_mode == "movies" else "video"

        qs_dict = render_context.value('query', lambda: parse_qs((sys.argv[2] if len(sys.argv) > 2 else "").lstrip('?')))
        current_playlist_id = qs_dict["playlistId"][0] if "playlistId" in qs_dict else None
        if not current_playlist_id and qs_dict.get('action') == ['liked_playlist']:
            current_playlist_id = ('likes' if render_context.value('tubehaus', is_tubehaus)
                                   else render_context.value('liked_playlist_id', liked_playlist_id))
        context_menus = self.video_menus(self.videoId, self.channelId, self.channel, title=self.title,
                                         playlist_id=current_playlist_id, dislike=True,
                                         history=qs_dict.get('action') == ['watch_history'])
        target_index = next((value for key in ('playlistVideoId', 'indexId', 'index')
                             if (value := self.get(key)) not in (None, '')), None)

        if current_playlist_id and target_index is not None:
            native = render_context.value('tubehaus', is_tubehaus)
            auth_enabled = self.tubehaus_account() if native else (val_auth or '').lower() == "true"
            editable = (current_playlist_id.startswith('HP') or current_playlist_id in ('likes', 'dislikes', 'wl')
                        if native else current_playlist_id.startswith('IVPL'))
            if auth_enabled and editable:
                context_menus.append((localizedString(60206), f"RunScript({getAddonId()},removeVideoFromPlaylist,{quote_plus(str(current_playlist_id))},{quote_plus(str(target_index))})"))

        if self.tubehaus_account():
            if current_playlist_id and current_playlist_id.startswith('HP') and self.get('index') is not None:
                context_menus.append((localizedString(49938), 'RunPlugin(' + buildUrl('plugin://' + getAddonId() + '/', action='server_manage', op='move', playlistId=current_playlist_id, index=self.get('index'), videoId=self.videoId, profile=render_context.value('menu_backend', read_backend).namespace) + ')'))
        li = ListItem(self.title, path, infoLabels=self.labels(self.title, self.plot, mediatype=media_type), streamInfos={"video": {"duration": self.duration}}, contextMenus=context_menus)


        # --- IDENTIFIKÁTOR PRO SPONSORBLOCK ( A BYLO MOŽNÉ ZOBRAZIT KONTEXTOVÉ MENU )


        li.setProperty('Addon.ID', 'plugin.video.tube_er')

        # Explicit source modes use only the worker for the selected source;
        # do not attach stale files or tracks from a different playback source.
        if subtitles_enabled() and xbmcaddon.Addon("plugin.video.tube_er").getSetting("subtitles.source") in ("", "auto"):
            auto_translate, target_lang = get_subs_settings()
            subs_list = []

            sub_dir = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/SUBTITLES/')
            local_sub = None
            try:
                files = find_subtitle_files(sub_dir, self.videoId)
                preferred = next((f for f in files if target_lang in f and 'AUTO' in f), None)
                if not preferred:
                    preferred = next((f for f in files if target_lang in f), None)
                if not preferred and files and xbmcaddon.Addon("plugin.video.tube_er").getSetting("subtitles.english_fallback") != "false":
                    preferred = files[0]
                if preferred:
                    physical_sub = os.path.join(sub_dir, preferred)
                    special_sub = f"special://masterprofile/DATA--TUBE/SUBTITLES/{preferred}"
                    local_sub = physical_sub
            except Exception:
                local_sub = os.path.join(sub_dir, f"{self.videoId}.{target_lang}.vtt")

            if local_sub and xbmcvfs.exists(local_sub):
                preferred_name = os.path.basename(local_sub)
                special_path = f"special://masterprofile/DATA--TUBE/SUBTITLES/{preferred_name}"
                subs_list.append(special_path)
            else:
                def get_cookie_string():
                    addon = None
                    try:
                        addon = xbmcaddon.Addon("plugin.video.tube_er")
                        cookie_path = addon.getSetting("auth.youtube_cookies")
                    except:
                        cookie_path = ""
                    finally:
                        if addon: del addon

                    try:
                        if not cookie_path:
                            cookie_path = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/COOKIES/cookies.txt')
                        if not xbmcvfs.exists(cookie_path): return ""

                        f = xbmcvfs.File(cookie_path)
                        content = f.read()
                        f.close()

                        cookies = [f"{p.split('\t')[5]}={p.split('\t')[6]}" for p in content.split('\n') if not p.startswith('#') and p.strip() and len(p.split('\t')) >= 7]
                        return "; ".join(cookies)
                    except:
                        return ""

                subs = self.get("subtitles") or {}
                auto_subs = self.get("automatic_captions") or {}
                best_url = None

                def get_vtt_url(tracks):
                    if not tracks: return None
                    for t in tracks:
                        if t.get('ext') == 'vtt': return t.get('url')
                    return tracks[0].get('url', '').replace("fmt=srv3", "fmt=vtt").replace("fmt=json3", "fmt=vtt")

                def get_translated_key(sub_dict, target):
                    for k in sub_dict.keys():
                        if k.endswith(f"-{target}"):
                            return k
                    return None

                if target_lang in subs:
                    best_url = get_vtt_url(subs[target_lang])
                elif target_lang in auto_subs:
                    best_url = get_vtt_url(auto_subs[target_lang])
                elif auto_translate:
                    trans_key = get_translated_key(subs, target_lang)
                    if trans_key:
                        best_url = get_vtt_url(subs[trans_key])
                    else:
                        trans_key = get_translated_key(auto_subs, target_lang)
                        if trans_key:
                            best_url = get_vtt_url(auto_subs[trans_key])

                    if not best_url:
                        base_url = None
                        if "en" in subs: base_url = get_vtt_url(subs["en"])
                        elif "en" in auto_subs: base_url = get_vtt_url(auto_subs["en"])
                        elif subs: base_url = get_vtt_url(subs[list(subs.keys())[0]])
                        elif auto_subs: base_url = get_vtt_url(auto_subs[list(auto_subs.keys())[0]])

                        if base_url:
                            import re
                            base_url = re.sub(r'&tlang=[^&]+', '', base_url)
                            if "?" not in base_url: base_url += "?fmt=vtt"
                            elif "fmt=" not in base_url: base_url += "&fmt=vtt"
                            best_url = f"{base_url}&tlang={target_lang}"

                if best_url:
                    cookie_str = get_cookie_string()
                    if cookie_str:
                        best_url += f"|Cookie={quote(cookie_str)}&User-Agent={quote('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')}"
                    subs_list.append(best_url)

            if subs_list:
                li.setSubtitles(subs_list)
                try:
                    li.setProperty('tubeer.sub_path', subs_list[0])
                except:
                    pass

        li.setPath(path)
        artwork = self.get("videoArtwork")
        set_video_art(li, artwork if artwork is not None else select_video_artwork(self.thumbnail))

        try:
            info = li.getVideoInfoTag()
            info.setTitle(self.title)
            info.setPlot(self.plot)
            info.setMediaType(media_type)
            if self.channel:
                # info.setDirectors([self.channel]); info.setStudios([self.channel])
                apply_channel_metadata(info, self.channel)
            if date_str := publication_date(self.get("published")):
                info.setPremiered(date_str)
                li.setDateTime(date_str)
                info.setDateAdded(f"{date_str} 00:00:00")
                try: info.setYear(int(date_str.split("-")[0]))
                except: pass
            if self.duration and self.duration > 0: info.setDuration(int(self.duration))
            if self.get("likes"):
                try: info.setRating(float(10.0)); info.setVotes(int(self.get("likes")))
                except: pass
        except: pass
        return li

    def getItem(self, url): return self.makeItem(buildUrl(url, action="play", videoId=self.videoId))

class Videos(Contents): __ctor__ = Video

class BaseChannel(Item):
    __menus__ = [(46171, "RunPlugin(plugin://{addonId}/?action=channel_search_prompt&channelId={channelId}&channel={channel})"),
                 (46167, "Container.Update(plugin://{addonId}/?action=channel&channelId={channelId}&refresh=true)")]

    @property
    def title(self): return search_folder_label(self.get('channel', ''), channel=True)
    @property
    def plot(self): return "\n\n".join(self.__infos__("channel", "subscribersText", "description"))
    def getItem(self, url):
        li = ListItem(self.title, buildUrl(url, action="channel", channelId=self.channelId), isFolder=True, infoLabels=self.labels(self.title, self.plot), contextMenus=self.menus(channelId=self.channelId, channel=self.channel))
        art = get_dynamic_art("CHANNEL", fallback_thumb=self.thumbnail)
        li.setArt(art)
        li.setProperty("override_square", art.get("square", ""))
        return li

class Channel(BaseChannel):
    __menus__ = BaseChannel.__menus__ + [(60202, "RunScript({addonId},addChannelToFeed,{channelId},{channel})")]

class Channels(Contents): __ctor__ = Channel

class FeedChannel(BaseChannel):
    __menus__ = BaseChannel.__menus__ + [(60301, "RunScript({addonId},removeChannelFromFeed,{channelId})"), (60302, "RunScript({addonId},clearChannelsFromFeed)")]

class FeedChannels(Contents): __ctor__ = FeedChannel

class Playlist(Item):
    __menus__ = [
        (60208, "RunPlugin(plugin://{addonId}/?action=play_playlist&playlistId={playlistId}&shuffle=false)"),
        (60209, "RunPlugin(plugin://{addonId}/?action=play_playlist&playlistId={playlistId}&shuffle=true)"),
        (60201, "RunScript({addonId},goToChannel,{channelId})"),
        (60202, "RunScript({addonId},addChannelToFeed,{channelId},{channel})"),
        (60210, "Container.Update(plugin://{addonId}/?action=playlist&playlistId={playlistId}&refresh=true)"),
        (60211, "RunScript({addonId},renamePlaylist,{playlistId},{title})", (("auth.enabled", bool), True)),
        (60212, "RunScript({addonId},deletePlaylist,{playlistId})", (("auth.enabled", bool), True))
    ]

    @property
    def title(self): return search_folder_label(self.get('title', ''))
    @property
    def _infos_(self): return " • ".join(list(self.__infos__("viewsText", "videosText")))
    @property
    def infos(self): return "\n".join(list(self.__infos__("_infos_", "updatedText")))
    @property
    def plot(self): return "\n\n".join(self.__infos__("title", "channel", "infos", "description"))

    def getItem(self, url):
        menus = self.menus(playlistId=self.playlistId, channelId=self.channelId,
                           channel=self.channel, title=self.get('title', ''))
        if self.tubehaus_account():
            menus.append(download_audio_menu(url, playlistId=self.playlistId, title=self.get('title', '')))
        command = snapshot_command(url, self.playlistId, self.get('title', ''))
        if command:
            menus.append((localizedString(46140), command))
        li = ListItem(self.title, buildUrl(url, action="playlist", playlistId=self.playlistId), isFolder=True, infoLabels=self.labels(self.title, self.plot), contextMenus=menus)
        li.setArt(get_dynamic_art("PLAYLIST", fallback_thumb=self.thumbnail))
        return li


class Playlists(Contents): __ctor__ = Playlist


class Results(Contents):
    __ctor__ = None
    __types__ = {"video": Video, "channel": Channel, "playlist": Playlist}
    def __init__(self, items, **kwargs):
        addon = None
        try:
            addon = xbmcaddon.Addon("plugin.video.tube_er")
            val = addon.getSetting("features.hide_mixes")
            hide_mixes = (val.lower() == "true") if val else True
        except:
            hide_mixes = True
        finally:
            if addon: del addon

        super(Results, self).__init__(
            (self.__types__[item["type"]](item) for item in items if item and item.get("type") in self.__types__ and not (hide_mixes and item["type"] == "playlist" and item.get("playlistId", "").startswith("RD"))),
            **kwargs
        )
