# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: scripts.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import json
import os
import sys
import subprocess

import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import re
from invidious.backend import read_backend
from invidious.js_runtime import runtime_candidates, runtime_works
from invidious.diagnostics import show_diagnostics as showDiagnostics



from invidious.utils import (
    show_notification
)

from urllib.parse import (
    unquote_plus,
    parse_qs,
    urlsplit
)

from helper import (
    get_help_text
)

from nuttig import (
    containerUpdate,
    localizedString,
    getAddonId,
    playMedia
)

from iapc import (
    Client
)

from sys import (
    argv
)





def configureConnectSources():
    from invidious.connect_sources import configure
    configure()


def playFromYouTube(videoId):
    playMedia(f"plugin://{getAddonId()}/?action=play&yt=true&videoId={videoId}")


def playWithYouTube(videoId):
    playMedia(f"plugin://plugin.video.youtube/play/?incognito=true&video_id={videoId}")


def goToChannel(channelId):
    containerUpdate(f"plugin://{getAddonId()}/?action=channel&channelId={channelId}")


def show_runtime_help():
    # Načtení textu z nového modulu helper.py
    help_text = get_help_text()
    xbmcgui.Dialog().textviewer(localizedString(32022), help_text)


class RuntimeManager:
    def __init__(self):
        pass

    def log(self, msg):
        xbmc.log(f"[ TUBE.ER : RUNTIME ] {msg}", xbmc.LOGINFO)

    def notify(self, msg, is_error=False):
        show_notification(msg, title="[COLOR orange]| TUBE.ER : RUNTIME |[/COLOR]", is_error=is_error, time=5000)

    def install_deno(self):
        xbmc.executebuiltin("Addon.OpenSettings(script.yatse.kodi)")

    def install_qjs(self):
        xbmc.executebuiltin("RunScript(script.yatse.kodi,?action=quickjs_update_now)")


    def check_runtimes(self):
        results = []
        
        # --- 1. Kontrola YT-DLP Python modulu
        try:
            import yt_dlp
            results.append(f"[COLOR orange]• YT-DLP  ( SYSTEM ) :[/COLOR] [COLOR limegreen]OK  [ v. {yt_dlp.version.__version__} ][/COLOR]")
        except ImportError:
            try:
                addon_path = xbmcaddon.Addon("script.module.yt-dlp").getAddonInfo("path")
                _lib = os.path.join(xbmcvfs.translatePath(addon_path), 'lib')
                if _lib not in sys.path: sys.path.insert(0, _lib)

                import yt_dlp
                results.append(f"[COLOR orange]• YT-DLP  ( ADDON ) :[/COLOR] [COLOR limegreen]OK  [ v. {yt_dlp.version.__version__} ][/COLOR]")
            except Exception as e:
                results.append(f"[COLOR orange]• YT-DLP  ( PYTHON ) :[/COLOR] [COLOR red]CHYBA  [ {e} ][/COLOR]")

        # --- 2. Kontrola lokální YT-DLP binárky  ( pro CLI fallback )
        is_flatpak = os.path.exists('/.flatpak-info')
        try:
            cmd = ['/usr/bin/flatpak-spawn', '--host', '/usr/bin/yt-dlp', '--version'] if is_flatpak else ['yt-dlp', '--version']
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3, text=True, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                results.append(f"[COLOR orange]• YT-DLP  ( BINARY ) :[/COLOR] [COLOR limegreen]OK  [ v. {res.stdout.strip()} ][/COLOR]")
            else:
                results.append(f"[COLOR orange]• YT-DLP  ( BINARY ) :[/COLOR] [COLOR red]CHYBA  [ Kód {res.returncode} ][/COLOR]")
        except Exception:
            results.append(f"[COLOR orange]• YT-DLP  ( BINARY ): [/COLOR] [COLOR yellow]NENALEZENO  [ Fallback použije Modul ][/COLOR]")

        results.append("")
        for engine, label in (("deno", "Deno"), ("quickjs", "QuickJS")):
            source = next((source for source, path in runtime_candidates(engine)
                           if runtime_works(engine, path)), None)
            status = (f"[COLOR limegreen]FUNKČNÍ  [ {source} ][/COLOR]" if source else
                      "[COLOR red]NENALEZEN NEBO SELHAL TEST SPUŠTĚNÍ[/COLOR]")
            results.append(f"[COLOR orange]• {label} Engine :[/COLOR] {status}")

        msg = "\n".join(results)
        xbmcgui.Dialog().ok(localizedString(32024), msg)


def showRuntimeHelp(): show_runtime_help()
def installDeno(): RuntimeManager().install_deno()
def installQjs(): RuntimeManager().install_qjs()
def checkRuntimes(): RuntimeManager().check_runtimes()

def selectInstance(): return Client().instance.selectInstance()
def selectLocale(): return Client().instance.selectLocale()
def selectRegion(): return Client().instance.selectRegion()
def clearCache(): return Client().instance.clearCache()
def fetchSid(): return Client().instance.fetchSid()

def addChannelToFeed(channelId, channel): return Client().feed.addChannel(channelId, channel)
def removeChannelFromFeed(channelId): return Client().feed.removeChannel(channelId)
def clearChannelsFromFeed(): return Client().feed.clearChannels()

def updateQueryType(q): return Client().search.updateQueryType(q)
def updateQuerySort(q): return Client().search.updateQuerySort(q)
def removeQuery(q): return Client().search.removeQuery(q)
def clearHistory(): return Client().search.clearHistory()

def likeVideo(videoId): return Client().instance.likeVideo(videoId)

def _current_video_id(backend):
    player = xbmc.Player()
    if player.isPlayingVideo():
        try:
            info = player.getVideoInfoTag()
            profile = info.getUniqueID('tubeer.profile')
            if not profile or profile == backend.namespace:
                video_id = info.getUniqueID('tubeer.video')
                if re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id or ''):
                    return video_id
                for path in (player.getPlayingFile(), xbmc.getInfoLabel('Player.Filenameandpath')):
                    url = urlsplit(path or '')
                    if url.scheme != 'plugin' or url.netloc != getAddonId():
                        continue
                    video_id = parse_qs(url.query).get('videoId', [''])[0]
                    if re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
                        return video_id
        except (RuntimeError, ValueError):
            pass
    show_notification(localizedString(32025), is_error=True)
    return None


def _run_for_current_video(method):
    backend = read_backend()
    if video_id := _current_video_id(backend):
        return getattr(Client().instance, method)(video_id, expected_profile=backend.request_token)
    return False


def likeCurrentVideo():
    return _run_for_current_video('likeVideo')


def saveCurrentVideo():
    return _run_for_current_video('addVideoToPlaylistDialog')


def showCurrentVideoInfo():
    backend = read_backend()
    if not (video_id := _current_video_id(backend)):
        return False
    info = Client().instance.rawVideo(video_id, expected_profile=backend.request_token)
    if read_backend() != backend or xbmc.getInfoLabel('VideoPlayer.UniqueID(tubeer.video)') not in ('', video_id):
        return False
    metadata = info if isinstance(info, dict) else {}
    title = metadata.get('title') or xbmc.getInfoLabel('VideoPlayer.Title') or video_id
    author = metadata.get('author') or xbmc.getInfoLabel('VideoPlayer.Studio')
    description = metadata.get('description') or xbmc.getInfoLabel('VideoPlayer.Plot')
    details = '\n\n'.join(value for value in (author, description) if isinstance(value, str) and value.strip())
    xbmcgui.Dialog().textviewer(title, details or title)
    return True


def playQueuePosition(position, selected_path):
    try:
        index = int(position)
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        if not 0 <= index < playlist.size():
            return False
        queued = playlist[index]  # pyright: ignore[reportIndexIssue]  Kodi exposes PlayList indexing.
        if unquote_plus(queued.getPath()) != selected_path:
            return False
        response = xbmc.executeJSONRPC(json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GoTo',
            'params': {'playerid': xbmc.PLAYLIST_VIDEO, 'to': index},
        }))
        return json.loads(response).get('result') == 'OK'
    except (IndexError, RuntimeError, ValueError):
        return False


def videoChannelAction(operation, video_id):
    if operation not in ('open', 'follow') or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        return False
    backend = read_backend()
    client = Client()
    video = client.instance.rawVideo(video_id, expected_profile=backend.request_token)
    if read_backend() != backend:
        return False
    metadata = video if isinstance(video, dict) else {}
    channel_id = metadata.get('authorId')
    if not isinstance(channel_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', channel_id):
        show_notification(localizedString(60207), is_error=True)
        return False
    if operation == 'open':
        return goToChannel(channel_id)
    return client.feed.addChannel(channel_id, metadata.get('author') or channel_id,
                                  expected_profile=backend.request_token)


def removeLikedVideo(videoId): return Client().instance.removeLikedVideo(videoId)
def removeVideoFromPlaylist(playlistId, target_index): return Client().instance.removeVideoFromPlaylist(playlistId, target_index)
def deletePlaylist(playlistId): return Client().instance.deletePlaylist(playlistId)
def renamePlaylist(playlistId, current_title): return Client().instance.renamePlaylist(playlistId, current_title)
def addVideoToPlaylistDialog(videoId): return Client().instance.addVideoToPlaylistDialog(videoId)


def selectBackend():
    from invidious.server_ui import switch_backend
    return switch_backend()


def createPlaylist():
    return Client().instance.createPlaylist()


def manageYtDlpRuntime(operation):
    from invidious import ytdlp_runtime

    path = xbmcvfs.translatePath(ytdlp_runtime.KODI_PATH)
    if operation not in ('stable', 'nightly', 'rollback'):
        return
    try:
        details = (ytdlp_runtime.rollback(path) if operation == 'rollback'
                   else ytdlp_runtime.update(path, operation))
    except Exception as error:
        xbmc.log(f"TUBE.ER yt-dlp runtime {operation} failed ({type(error).__name__})", xbmc.LOGERROR)
        show_notification(localizedString(56994), is_error=True)
        return
    for component, (version, origin) in details.items():
        xbmc.log(f"TUBE.ER yt-dlp runtime {component}: {version} [{origin}]", xbmc.LOGINFO)
    show_notification(f"yt-dlp {details['yt_dlp'][0]} · EJS {details['ejs'][0]}")


def finishServerDownload(profile, kind, job, title, extension, target):
    from invidious.server_ui import ServerUI
    return ServerUI().finish_download(profile, kind, job, title, extension, target)


__scripts__ = {
    "selectBackend": selectBackend, "createPlaylist": createPlaylist,
    "playFromYouTube": playFromYouTube, "playWithYouTube": playWithYouTube, "goToChannel": goToChannel,
    "selectInstance": selectInstance, "selectLocale": selectLocale, "selectRegion": selectRegion,
    "clearCache": clearCache, "addChannelToFeed": addChannelToFeed, "removeChannelFromFeed": removeChannelFromFeed,
    "clearChannelsFromFeed": clearChannelsFromFeed, "likeVideo": likeVideo, "likeCurrentVideo": likeCurrentVideo,
    "saveCurrentVideo": saveCurrentVideo, "showCurrentVideoInfo": showCurrentVideoInfo,
    "playQueuePosition": playQueuePosition,
    "videoChannelAction": videoChannelAction,
    "removeLikedVideo": removeLikedVideo, "removeVideoFromPlaylist": removeVideoFromPlaylist,
    "deletePlaylist": deletePlaylist, "renamePlaylist": renamePlaylist, "addVideoToPlaylistDialog": addVideoToPlaylistDialog,
    "updateQueryType": updateQueryType, "updateQuerySort": updateQuerySort, "removeQuery": removeQuery,
    "clearHistory": clearHistory, "fetchSid": fetchSid, "showRuntimeHelp": showRuntimeHelp,
    "installDeno": installDeno, "installQjs": installQjs, "checkRuntimes": checkRuntimes,
    "configureConnectSources": configureConnectSources,
    "showDiagnostics": showDiagnostics, "manageYtDlpRuntime": manageYtDlpRuntime,
    "finishServerDownload": finishServerDownload
}


def dispatch(name, *args):
    if (not (script := __scripts__.get(name)) or not callable(script)):
        raise Exception(f"Invalid script '{name}'")
    script(*(unquote_plus(arg) for arg in args))



if __name__ == "__main__":
    dispatch(*argv[1:])
