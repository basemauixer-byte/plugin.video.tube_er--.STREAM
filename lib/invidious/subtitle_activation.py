"""Optional late activation of locally prepared captions for the current play."""
import os
import re
import threading
import time

import xbmc
import xbmcaddon
import xbmcvfs

from .backend import read_backend
from .subtitle_listing import find_subtitle_files
from .subtitle_policy import subtitles_enabled


def _allowed():
    if not subtitles_enabled():
        return False
    addon = xbmcaddon.Addon('plugin.video.tube_er')
    return (addon.getSetting('subtitles.source') in ('', 'auto')
            and addon.getSetting('subtitles.auto_translate').lower() in ('', 'true'))


def activate_later(item):
    """Keep the legacy local-file fallback without acting on a different video."""
    try:
        if not _allowed():
            return
        tag = item.getVideoInfoTag()
        video_id = tag.getUniqueID('tubeer.video')
        playback = tag.getUniqueID('tubeer.playback')
        profile = tag.getUniqueID('tubeer.profile')
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id or '') or not playback or not profile:
            return
        supplied = item.getProperty('tubeer.sub_path')
    except Exception:
        return

    def run():
        try:
            player = xbmc.Player()
            def current():
                if not _allowed() or not player.isPlayingVideo():
                    return False
                tag = player.getVideoInfoTag()
                return (tag.getUniqueID('tubeer.video') == video_id
                        and tag.getUniqueID('tubeer.playback') == playback
                        and tag.getUniqueID('tubeer.profile') == profile
                        and read_backend().namespace == profile)

            for _ in range(30):
                if not _allowed():
                    return
                if current():
                    time.sleep(1.5)
                    if not current():
                        return
                    # The resolver may already have attached and enabled a track.
                    try:
                        if player.getSubtitles():
                            return
                    except Exception:
                        pass
                    path = supplied if supplied and xbmcvfs.exists(supplied) else ''
                    addon = xbmcaddon.Addon('plugin.video.tube_er')
                    language = (addon.getSetting('subtitles.target_lang') or 'cs').upper()
                    fallback = addon.getSetting('subtitles.english_fallback') != 'false'
                    root = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/SUBTITLES/')
                    directory = os.path.join(root, video_id)
                    if not path and os.path.isdir(directory):
                        files = sorted(name for name in os.listdir(directory) if name.endswith('.vtt'))
                        files = [name for name in files if name.upper().startswith(language + ' - ')] or (files if fallback else [])
                        if files:
                            path = os.path.join(directory, files[0])
                    if not path and os.path.isdir(root):
                        files = find_subtitle_files(root, video_id)
                        chosen = next((name for name in files if language in name.upper() and 'AUTO' in name.upper()), None)
                        chosen = chosen or next((name for name in files if language in name.upper()), None)
                        if not chosen and fallback and files:
                            chosen = files[0]
                        if chosen:
                            path = os.path.join(root, chosen)
                    if path and xbmcvfs.exists(path) and current():
                        player.setSubtitles(xbmcvfs.translatePath(path))
                        if current():
                            player.showSubtitles(True)
                    return
                time.sleep(0.5)
        except Exception:
            pass

    try:
        threading.Thread(target=run, name='TUBEER-subtitle-activation', daemon=True).start()
    except RuntimeError:
        pass
