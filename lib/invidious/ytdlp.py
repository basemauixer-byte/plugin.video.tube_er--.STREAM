# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: ytdlp.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import os
import re
import sys
import time
import json
import threading
import subprocess
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from invidious.js_runtime import pick_runtimes
from invidious import ytdlp_runtime
from invidious.streaming import normalize_server_video, caption_url, add_youtube_cookies
from invidious.subtitle_policy import subtitles_enabled
from invidious.resource_proxy import original_data, media_url

import xbmc
import xbmcvfs
import xbmcaddon


from invidious.extract import (
    YtDlpVideo
)

from nuttig import (
    localizedString,
    addonIsEnabled,
    selectDialog,
    okDialog
)

from iapc import (
    Client,
    RequestError
)





try:
    from invidious.dash_builder import build_dash_manifest, select_dash_formats
    DASH_BUILDER_AVAILABLE = True
except ImportError:
    DASH_BUILDER_AVAILABLE = False





def _get_yt_dlp(logger):
    try:
        runtime = ytdlp_runtime.load(xbmcvfs.translatePath(ytdlp_runtime.KODI_PATH))
    except (OSError, ytdlp_runtime.Unavailable) as error:
        logger.info(f"YT-DLP PRIVATE RUNTIME UNAVAILABLE [{error}]")
    else:
        for component, (version, path) in runtime.details.items():
            logger.info(f"YT-DLP PRIVATE RUNTIME {component}: {version} [{path}]")
        return runtime

    module = _legacy_yt_dlp()
    if module is not None:
        version = getattr(getattr(module, 'version', None), '__version__', 'unknown')
        logger.info(f"YT-DLP LEGACY MODULE: {version} [{module.__file__}]")
    return module


def _legacy_yt_dlp():
    try:
        import yt_dlp
        return yt_dlp
    except ImportError:
        try:

            # --- Použijeme dočasnou instanci jen pro externí addon, u kterého Singleton nepomůže

            ext_addon = xbmcaddon.Addon("script.module.yt-dlp")
            addon_path = ext_addon.getAddonInfo("path")
            _lib = os.path.join(xbmcvfs.translatePath(addon_path), 'lib')

            if _lib not in sys.path:
                sys.path.insert(0, _lib)
            import yt_dlp
            return yt_dlp
        except Exception:
            return None
        finally:
            try: del ext_addon
            except: pass


from nuttig import getSetting


# --- Original reader (incorrectly replaced False/0 with defaults):
# def _get_setting(setting_id, setting_type, default=None):
#     try:
#         val = getSetting(setting_id, setting_type)
#         if val in [None, "", 0, False] and default is not None:
# 
#             # --- getSetting vrací typované defaulty, pokud je hodnota prázdná
# 
#             return val if val else default
#         return val
#     except Exception:
#         return default
def _get_setting(setting_id, setting_type, default=None):
    try:
        value = getSetting(setting_id, setting_type)
        # False and zero are valid user choices, not missing settings.
        return default if value is None or value == "" else value
    except Exception:
        return default





def _subtitle_source():
    if not subtitles_enabled():
        return 'off'
    source = _get_setting('subtitles.source', str, 'auto')
    return source if source in ('auto', 'server', 'youtube', 'off') else 'auto'


class YtDlp(object):

    def __init__(self, logger):
        self.logger = logger.getLogger(component="yt-dlp")
        self._use_dash = None
        self._max_resolution = None
        self._disable_opus_hls = None
        self._prefer_hls = None
        self._quality_format = None
        self._prompt_quality = None
        self._default_quality = None
        self._dash_fallback = None
        self._force_dash_builder = None
        self._js_enabled = None
        self._js_runtime = None
        self._ytdlp_local_mode = None
        self._ytdlp_remote_components = None
        self._ytdlp_player_clients = None
        self.__service_id__ = "service.yt-dlp"
        self._subtitle_generation = 0
        self._active_video_id = None
        self._subtitle_server_fetcher = None

    def __setup__(self):
        self._subtitle_generation += 1  # Invalidate workers after any settings change.
        self._use_dash = _get_setting("streaming.use_dash", bool, True)
        self._max_resolution = int(_get_setting("streaming.max_resolution", str, "0") or "0")
        self._disable_opus_hls = _get_setting("streaming.disable_opus_hls", bool, True)
        self._prefer_hls = _get_setting("streaming.prefer_hls", bool, False)
        self._quality_format = _get_setting("streaming.quality_format", str, "bestvideo+bestaudio/best")
        self._prompt_quality = _get_setting("streaming.prompt_quality", bool, False)
        self._default_quality = _get_setting("streaming.default_quality", str, "best")
        self._dash_fallback = _get_setting("streaming.dash_fallback", bool, True)
        self._js_enabled = _get_setting("js.enabled", bool, True)
        self._js_runtime = _get_setting("js.runtime", str, "auto")
        self._force_dash_builder = _get_setting("streaming.force_dash_builder", bool, False)
        self._force_dash_hosts = _get_setting("streaming.force_dash_hosts", str, "").strip()

        try:
            from invidious.backend import read_backend
            instance_uri = read_backend().url
            if self._force_dash_hosts and instance_uri:
                hosts = [h.strip() for h in self._force_dash_hosts.split(',') if h.strip()]
                for h in hosts:
                    if h and h in instance_uri:
                        self._force_dash_builder = True
                        self.logger.info(f"INFO  ::  FORCE INTERNAL DASH BUILDER FOR HOST MATCH  [ {h} ]")
                        break
        except Exception:
            pass

        self._ytdlp_local_mode = _get_setting("ytdlp.local_mode", bool, False)
        self._ytdlp_remote_components = _get_setting("ytdlp.remote_components", bool, True)
        self._ytdlp_player_clients = _get_setting("ytdlp.player_clients", str, "default,tv,android")


    def __stop__(self):
        self._subtitle_generation += 1
        self._active_video_id = ''
        self.logger.info("stopped")


    def _get_quality_options(self):
        return [
            ("best", localizedString(45421)),
            ("bestvideo*", localizedString(45422)),
            ("1080p", localizedString(45423)),
            ("720p", localizedString(45424)),
            ("480p", localizedString(45425)),
            ("360p", localizedString(45426)),
            ("worst", localizedString(45427)),
            ("custom", localizedString(45428) if "45428" in dir(localizedString) else "[ VLASTNÍ FORMÁT ]"),
        ]


    def _select_quality_interactive(self):
        options = self._get_quality_options()
        labels = [opt[1] for opt in options]
        preselect = next((i for i, opt in enumerate(options) if opt[0] == self._default_quality), 0)
        index = selectDialog(labels, heading=45400, preselect=preselect)
        if index > -1:
            return options[index][0]
        return self._default_quality


    def _get_player_clients(self):
        clients = [c.strip() for c in self._ytdlp_player_clients.split(",") if c.strip()]
        # --- Ověřeno 2026-10-27: tv,ios,web vrací "The page needs to be reloaded"
        # s cookies i bez nich. Výchozí klienti stejného yt-dlp fungují i s CS titulky.
        # Stejnou volbu musí použít přehrávání a oba downloadery titulků.
        if clients == ["tv", "ios", "web"]:
            self.logger.warning("WARNING  ::  CLIENTS tv,ios,web FAILED COMPATIBILITY CHECK - USING YT-DLP DEFAULT CLIENTS")
            return ["default"]
        return clients or ["default"]


    def _build_format_selector(self, quality=None):
        if quality is None: quality = self._default_quality

        if quality == "custom":
            format_str = self._quality_format
        else:
            if self._height_limit(quality) > 0:
                res = self._height_limit(quality)
                video = "worstvideo" if quality == "worst" else "bestvideo*" if quality == "bestvideo*" else "bestvideo"
                audio, fallback = ("worstaudio", "worst") if quality == "worst" else ("bestaudio", "best")
                format_str = f"{video}[height<={res}]+{audio}/{fallback}[height<={res}]"
            else:
                if quality == "best": format_str = "bestvideo+bestaudio/best"
                elif quality == "bestvideo*": format_str = "bestvideo*+bestaudio/best"
                elif quality in ["1080p", "720p", "480p", "360p"]:
                    res = quality.replace("p", "")
                    format_str = f"bestvideo[height<={res}]+bestaudio/best[height<={res}]"
                elif quality == "worst": format_str = "worstvideo+worstaudio/worst"
                else: format_str = "bestvideo+bestaudio/best"

        if self._disable_opus_hls and quality != "custom":
            format_str = format_str.replace("bestaudio", "bestaudio[acodec!=opus]").replace("/best", "/best[acodec!=opus]").replace("worstaudio", "worstaudio[acodec!=opus]").replace("/worst", "/worst[acodec!=opus]")

        return format_str


    # --- Original builder selection (including the empty compatibility shim):
    #     def _build_dash_from_formats(self, video_data):
    #         if not DASH_BUILDER_AVAILABLE: return None
    # 
    #         try:
    #             formats = video_data.get('requested_formats', [])
    #             if not formats: formats = video_data.get('formats', [])
    # 
    #             max_height = self._max_resolution if self._max_resolution > 0 else 1080
    #             _compat = None
    #             if self._force_dash_builder:
    #                 try:
    #                     from invidious import dash_compat as _compat
    #                     dash_video, dash_audio = _compat.select_dash_formats(formats, maxheight=max_height)
    #                 except Exception:
    #                     dash_video, dash_audio = select_dash_formats(formats, maxheight=max_height)
    #             else:
    #                 dash_video, dash_audio = select_dash_formats(formats, maxheight=max_height)
    # 
    #             try:
    #                 from invidious.playback_helpers import pick_best_dash_video_format
    #             except Exception: pick_best_dash_video_format = None
    # 
    #             if dash_video and pick_best_dash_video_format is not None:
    #                 max_h = int(self._max_resolution) if self._max_resolution and int(self._max_resolution) > 0 else None
    #                 if max_h:
    #                     max_w = int(max_h * 16 / 9)
    #                     best = pick_best_dash_video_format(dash_video, max_w)
    #                     if best is not None: dash_video = [best]
    # 
    #             if not dash_video: return None
    # 
    #             duration = video_data.get('duration', 600)
    #             if _compat is not None: manifest_url = _compat.build_dash_manifest(duration, dash_video, dash_audio)
    #             else: manifest_url = build_dash_manifest(duration, dash_video, dash_audio)
    # 
    #             return manifest_url
    #         except Exception as e: self.logger.error(f"ERROR  ::  FAILED TO BUILD DASH MANIFEST  :  {e}")
    #         return None

    def _height_limit(self, quality=None):
        limit = self._max_resolution or 0
        quality = quality or self._default_quality
        if quality and quality.endswith('p') and quality[:-1].isdigit():
            requested = int(quality[:-1])
            limit = min(limit, requested) if limit else requested
        return limit

    def _dash_formats(self, data, quality=None):
        quality = quality or self._default_quality
        formats = data.get('formats') or data.get('requested_formats') or []
        if quality == 'custom':
            # A single selected format lives at top level; never replace it with the whole catalogue.
            formats = data.get('requested_formats') or [data]
        if self._disable_opus_hls and quality != 'custom':
            formats = [f for f in formats if not str(f.get('acodec', '')).startswith('opus')]
        video, audio = select_dash_formats(formats, maxheight=0 if quality == 'custom' else self._height_limit(quality))
        if quality == 'worst':
            video = video[:1]
        return video, audio

    def _build_dash_from_formats(self, video_data, quality=None):
        if not DASH_BUILDER_AVAILABLE:
            return None
        try:
            video, audio = self._dash_formats(video_data, quality)
            if not video:
                return None
            # Always the real builder. dash_compat is an empty test shim.
            return build_dash_manifest(video_data.get('duration') or 0, video, audio)
        except Exception as error:
            self.logger.warning(f"INTERNAL DASH BUILD FAILED: {type(error).__name__}")
            return None

    def _cookie_file(self):
        custom = _get_setting('auth.youtube_cookies', str, '')
        custom = xbmcvfs.translatePath(custom) if custom else ''
        default = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/COOKIES/cookies.txt')
        return custom if custom and os.path.isfile(custom) else default

    def _queue_subtitles(self, result, videoId, playback_source):
        if not self._subtitle_request_current(videoId):
            return
        source = _subtitle_source()
        if source == 'off':
            return
        auto_translate = _get_setting('subtitles.auto_translate', str, 'true').lower() == 'true'
        language = (_get_setting('subtitles.target_lang', str, 'cs') or 'cs').strip().lower()
        if not re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]{2,8})*', language):
            self.logger.warning('SUBTITLES: invalid target language code')
            return
        retention = _get_setting('subtitles.retention_hours', int, 24)
        english_fallback = _get_setting('subtitles.english_fallback', str, 'true').lower() != 'false'
        generation = self._subtitle_generation
        server_fetcher = self._subtitle_server_fetcher

        def worker():
            caption_result = result
            if source == 'server' and playback_source != 'server':
                data = server_fetcher(videoId) if server_fetcher else None
                if not data or data.get('videoId') != videoId:
                    self.logger.info('SERVER SUBTITLES UNAVAILABLE')
                    return
                caption_result = normalize_server_video(data, data.get('_server_base', ''))
                caption_result['url'] = result.get('url', '')
            elif source == 'youtube' and playback_source == 'server':
                caption_result = dict(result, subtitles={}, automatic_captions={}, _tubehaus_base=None)
            caption_result = dict(caption_result, _subtitle_policy=source,
                                  _subtitle_generation=generation, _subtitle_origin=(
                                      'server' if source == 'server' else 'youtube' if source == 'youtube' else playback_source))
            if not self._subtitle_request_current(videoId, caption_result):
                return
            self.logger.info(f'SUBTITLES REQUEST mode={source} source={caption_result["_subtitle_origin"]}')
            self._process_and_clean_subtitles(
                caption_result, videoId, self._cookie_file(), auto_translate,
                language, retention, allow_downloader=source != 'server',
                force_downloader=source == 'youtube', english_fallback=english_fallback)

        threading.Thread(target=worker, daemon=True).start()

    def _playable_result(self, result, videoId, playback_source='youtube'):
        self._subtitle_generation += 1
        self._queue_subtitles(result, videoId, playback_source)
        # Avoid a second, synchronous Kodi subtitle fetch delaying AV startup.
        playable = dict(result, subtitles={}, automatic_captions={})
        return YtDlpVideo(playable)

    def _subtitle_request_current(self, videoId, result=None):
        if not subtitles_enabled():
            return False
        if self._active_video_id is not None and self._active_video_id != videoId:
            return False
        if result and '_subtitle_policy' in result:
            return (result['_subtitle_policy'] == _subtitle_source()
                    and result.get('_subtitle_generation') == self._subtitle_generation)
        return True

    def _subtitle_player_ready(self, videoId, result):
        if not self._subtitle_request_current(videoId, result) or not xbmc.Player().isPlayingVideo():
            return False
        try:
            playing = xbmc.Player().getPlayingFile()
            if isinstance(playing, str) and playing:
                return videoId in playing or playing.split('|', 1)[0] == result.get('url', '').split('|', 1)[0]
        except Exception:
            pass
        return True

    def _download_vtt(self, url, cookie_file, timeout=8):
        try:
            headers = {'User-Agent': 'Mozilla/5.0'}
            request = urllib.request.Request(url, headers=headers)
            # Original code sent a concatenation of every browser cookie (HTTP 413).
            add_youtube_cookies(request, cookie_file)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read().decode('utf-8-sig')
            if not data.lstrip().startswith('WEBVTT'):
                raise ValueError('Caption response is not VTT')
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(original_data(url)).query)
            native_translation = '/api/p/sub/' in urllib.parse.urlsplit(original_data(url)).path and 'tl' in query
            target = query.get('tlang', query.get('tl', [None]) if native_translation else [None])[0]
            language = re.search(r'^Language:\s*(\S+)', data, re.MULTILINE | re.IGNORECASE)
            if target and language and language[1].split('-')[0] != target.split('-')[0]:
                raise ValueError('Caption server ignored the requested translation')
            if target and not language and not (native_translation and target == 'en'):
                # Some instance caption endpoints ignore tlang without declaring Language.
                # Compare with the untranslated response before labeling it as Czech.
                parts = urllib.parse.urlsplit(original_data(url))
                original_query = [(key, value) for key, value in urllib.parse.parse_qsl(parts.query)
                                  if key not in ('tlang', 'tl') or (key == 'tl' and not native_translation)]
                if native_translation:
                    original_query.append(('tl', 'en'))
                original_url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(original_query)))
                original_request = urllib.request.Request(media_url(original_url), headers=headers)
                add_youtube_cookies(original_request, cookie_file)
                with urllib.request.urlopen(original_request, timeout=timeout) as response:
                    original = response.read().decode('utf-8-sig')
                if data.strip() == original.strip():
                    raise ValueError('Caption translation was not applied')
            return data
        except Exception as error:
            # Log status without the signed caption URL or cookie values.
            status = f" HTTP {error.code}" if getattr(error, 'code', None) else ''
            self.logger.warning(f"CAPTION FETCH FAILED ({type(error).__name__}{status})")
            return None

    def _vtt_file_language(self, path):
        try:
            with open(path, encoding='utf-8-sig') as stream:
                header = stream.read(4096)
            if not header.lstrip().startswith('WEBVTT'):
                return ''  # Invalid file, distinct from a valid VTT with no language header.
            language = re.search(r'^Language:\s*(\S+)', header, re.MULTILINE | re.IGNORECASE)
            return language[1].split('-')[0].lower() if language else None
        except (OSError, UnicodeError):
            return ''

    def _verify_media_url(self, url, headers=None, hls=False):
        try:
            headers = dict(headers or {})
            headers['Range'] = 'bytes=0-6' if hls else 'bytes=0-0'
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=2) as response:
                prefix = response.read(7 if hls else 1)
                return response.status in (200, 206) and (prefix == b'#EXTM3U' if hls else bool(prefix))
        except Exception:
            return False

    def _verify_server_formats(self, result, quality):
        video, audio = self._dash_formats(result, quality)
        if not video or not audio:
            return False
        def probe(fmt):
            return self._verify_media_url(fmt['url'], fmt.get('http_headers'))
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                return all(pool.map(probe, (video[-1], audio[0])))
        except Exception:
            return False

    def server_video(self, data, videoId, use_dash=None, quality=None, **kwargs):
        if not isinstance(data, dict) or data.get('error') or data.get('videoId') != videoId:
            return None
        self._active_video_id = videoId
        quality = quality or self._default_quality
        # Arbitrary yt-dlp selectors cannot be faithfully applied to API formats.
        if quality == 'custom':
            return None
        result = normalize_server_video(data, data.get('_server_base', ''))
        use_dash = self._use_dash if use_dash is None else use_dash
        verify = _get_setting('streaming.verify_media', bool, True)
        if result.get('hls_url') and (result['is_live'] or self._prefer_hls):
            if verify and not self._verify_media_url(result['hls_url'], hls=True):
                return None
            result.update(url=result['hls_url'], manifestType='hls', mimeType='application/x-mpegURL')
        elif not use_dash:
            formats = [f for f in result['muxed_formats']
                       if not self._height_limit(quality) or f.get('height', 0) <= self._height_limit(quality)]
            if not formats:
                return None
            chosen = sorted(formats, key=lambda f: f.get('height', 0))[0 if quality == 'worst' else -1]
            if verify and not self._verify_media_url(chosen['url'], chosen.get('http_headers')):
                return None
            result.update(url=chosen['url'], manifestType=None, mimeType='video/' + chosen['ext'])
        else:
            if verify and not self._verify_server_formats(result, quality):
                self.logger.warning('SERVER MEDIA UNAVAILABLE - TRYING NEXT PLAYBACK SOURCE')
                return None
            url = self._build_dash_from_formats(result, quality)
            if not url:
                return None
            result.update(url=url, manifestType='mpd', mimeType='application/dash+xml')
        return self._playable_result(result, videoId, playback_source='server')

    def _get_js_runtimes_dict(self):
        return pick_runtimes(self._js_runtime, self.logger)

    def _clean_vtt_text(self, vtt_data):
        vtt_data = re.sub(r'((?:\d{2}:)?\d{2}:\d{2}\.\d{3}\s*-->\s*(?:\d{2}:)?\d{2}:\d{2}\.\d{3}).*', r'\1', vtt_data)
        vtt_data = re.sub(r'</?c[^>]*>', '', vtt_data)
        vtt_data = re.sub(r'<(?:\d{2}:)?\d{2}:\d{2}\.\d{3}>', '', vtt_data)

        blocks = re.split(r'\n\s*\n', vtt_data)
        new_blocks = []
        prev_lines = []

        for block in blocks:
            if '-->' in block:
                parts = block.split('\n', 1)
                if len(parts) == 2:
                    timing = parts[0]
                    text = parts[1]
                    current_lines = [line.strip() for line in text.split('\n') if line.strip()]

                    overlap_size = 0
                    for i in range(min(len(current_lines), len(prev_lines)), 0, -1):
                        if current_lines[:i] == prev_lines[-i:]:
                            overlap_size = i
                            break

                    unique_lines = current_lines[overlap_size:]
                    if not unique_lines:
                        unique_lines = current_lines

                    if unique_lines:
                        new_blocks.append(f"{timing}\n" + "\n".join(unique_lines))

                    prev_lines = current_lines
            else:
                if block.strip():
                    new_blocks.append(block)

        return "\n\n".join(new_blocks)


    def _clean_vtt_file(self, file_path):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                vtt_data = f.read()

            cleaned_data = self._clean_vtt_text(vtt_data)

            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(cleaned_data)
        except Exception as e:
            self.logger.error(f"ERROR  ::  VTT CLEAN-UP FAILED FOR  [ {file_path} ] : {e}")


    def _cleanup_old_subtitles(self, sub_dir, retention_hours):
        try:
            if retention_hours <= 0: return
            if not xbmcvfs.exists(sub_dir): return
            current_time = time.time()
            max_age_seconds = retention_hours * 3600

            for root, dirs, files in os.walk(sub_dir, topdown=False):
                for f in files:
                    if f.endswith(".vtt"):
                        file_path = os.path.join(root, f)
                        try:
                            if os.path.isfile(file_path):
                                file_age = current_time - os.path.getmtime(file_path)
                                if file_age > max_age_seconds:
                                    os.remove(file_path)
                                    self.logger.info(f"INFO  ::  DELETED OLD SUBTITLE FILE  [ {file_path} ]")
                        except Exception: pass

                if root != sub_dir:
                    try:
                        if not os.listdir(root):
                            os.rmdir(root)
                    except: pass
        except Exception as e:
            self.logger.error(f"ERROR  ::  GLOBAL SUBTITLE CLEANUP FAILED  [ {e} ]")


    def _get_clean_subtitle_path(self, sub_dir, videoId, target_lang):
        vid_dir = os.path.join(sub_dir, videoId)
        if not xbmcvfs.exists(vid_dir): xbmcvfs.mkdirs(vid_dir)
        lang_upper = target_lang.upper()
        filename = f"{lang_upper} - AUTO.vtt"
        return os.path.join(vid_dir, filename), vid_dir, lang_upper


    def _process_and_clean_subtitles(self, result, videoId, cookie_path, auto_translate, target_lang, retention_hours,
                                     allow_downloader=True, force_downloader=False, english_fallback=True):
        if not result or not self._subtitle_request_current(videoId, result): return
        if result.get('_subtitle_policy') == 'server':
            allow_downloader = False
        try:
            sub_dir = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/SUBTITLES/')
            if not xbmcvfs.exists(sub_dir): xbmcvfs.mkdirs(sub_dir)

            local_sub_path, vid_dir, lang_upper = self._get_clean_subtitle_path(sub_dir, videoId, target_lang)

            try:
                if xbmcvfs.exists(vid_dir):
                    for f in os.listdir(vid_dir):
                        if f.endswith(".vtt"): os.remove(os.path.join(vid_dir, f))
                for f in os.listdir(sub_dir):
                    if f.startswith(videoId) and f.endswith(".vtt"): os.remove(os.path.join(sub_dir, f))
                self._cleanup_old_subtitles(sub_dir, retention_hours)
            except: pass

            # --- Original all-domain cookie concatenation (never send this header):
            # cookie_str = ""
            # if os.path.exists(cookie_path):
            #     with open(cookie_path, 'r', encoding='utf-8') as f:
            #         cookies = [f"{p.split('\t')[5]}={p.split('\t')[6]}" for p in f.read().splitlines() if not p.startswith('#') and p.strip() and len(p.split('\t')) >= 7]
            #         cookie_str = "; ".join(cookies)
            # The cookie file is now applied per URL through CookieJar.

            subs = result.get("subtitles", {})
            auto_subs = result.get("automatic_captions", {})
            best_url = None


            def get_vtt_url(tracks):
                if not tracks: return None
                for t in tracks:
                    if t.get('ext') == 'vtt': return t.get('url')
                url = tracks[0].get('url', '')
                return re.sub(r'fmt=(json3|srv1|srv2|srv3|ttml)', 'fmt=vtt', url)


            def get_translated_key(sub_dict, target):
                for k in sub_dict.keys():
                    # Original: endswith("-cs") selected English FROM Czech.
                    # yt-dlp uses target-first keys, e.g. cs-en means Czech from English.
                    if k.startswith(f"{target}-"):
                        return k
                return None

            if target_lang in subs:
                best_url = get_vtt_url(subs[target_lang])
            elif target_lang in auto_subs:
                best_url = get_vtt_url(auto_subs[target_lang])

            if not best_url and auto_translate:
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
                        # Original string appending could leave two conflicting tlang values.
                        best_url = caption_url(base_url, target_lang)

            if best_url:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(original_data(best_url)).query)
                best_url = caption_url(best_url, target_lang if query.get('tlang') else None)

            # --- Original direct download is preserved below; failures now reach the downloader fallback.
            #             if best_url:
            #                 req = urllib.request.Request(best_url, headers={
            #                     'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            #                     'Cookie': cookie_str
            #                 })
            #                 with urllib.request.urlopen(req, timeout=10) as response:
            #                     vtt_data = response.read().decode('utf-8')
            # TubeHaus generates translations on its own endpoint (including its
            # server-side caption fallback), not through YouTube's tlang API.
            server_translation = None
            if auto_translate and result.get('_tubehaus_base'):
                server_translation = media_url(
                    result['_tubehaus_base'].rstrip('/') + '/api/p/sub/'
                    + urllib.parse.quote(videoId, safe='') + '.vtt?'
                    + urllib.parse.urlencode({'tl': target_lang}))
            if server_translation and target_lang not in subs and target_lang not in auto_subs:
                best_url = server_translation
            timeout = 125 if best_url == server_translation and server_translation else 8
            vtt_data = self._download_vtt(best_url, cookie_path, timeout=timeout) if best_url else None
            if not vtt_data and server_translation and best_url != server_translation:
                vtt_data = self._download_vtt(server_translation, cookie_path, timeout=125)
            if not self._subtitle_request_current(videoId, result):
                return
            caption_language = target_lang
            if (not vtt_data and not allow_downloader and auto_translate
                    and english_fallback and target_lang != 'en'):
                english_url = get_vtt_url(subs.get('en') or auto_subs.get('en'))
                if english_url:
                    vtt_data = self._download_vtt(caption_url(english_url), cookie_path)
                    if vtt_data:
                        caption_language, lang_upper = 'en', 'EN'
                        local_sub_path = os.path.join(vid_dir, 'EN - FALLBACK.vtt')
            if not self._subtitle_request_current(videoId, result):
                return
            if vtt_data:
                cleaned_data = self._clean_vtt_text(vtt_data)

                # Cleanup may have removed the newly created, still empty directory.
                os.makedirs(vid_dir, exist_ok=True)
                with open(local_sub_path, 'w', encoding='utf-8') as f:
                    f.write(cleaned_data)

                result['subtitles'] = {caption_language: [{'url': local_sub_path, 'ext': 'vtt', 'name': f"{lang_upper} - AUTO"}]}
                result['automatic_captions'] = {}
                self.logger.info(f"SUBTITLES SAVED source={result.get('_subtitle_origin', 'unknown')} language={caption_language}")

                try:
                    def _activate_after_write(path):
                        try:
                            full = xbmcvfs.translatePath(path)
                            for _ in range(30):
                                if not self._subtitle_request_current(videoId, result): return
                                if self._subtitle_player_ready(videoId, result):
                                    time.sleep(0.25)
                                    if not self._subtitle_player_ready(videoId, result): continue
                                    try: xbmc.Player().setSubtitles(full)
                                    except: pass
                                    try: xbmc.Player().showSubtitles(True)
                                    except: pass

                                    try:
                                        resp = xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "method": "Player.GetActivePlayers", "id": 1}))
                                        players = json.loads(resp).get('result', [])
                                        if players:
                                            pid = players[0].get('playerid')
                                            xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "method": "Player.AddSubtitle", "params": {"playerid": pid, "subtitle": full}, "id": 1}))
                                    except: pass
                                    return
                                time.sleep(0.5)
                        except: pass

                    threading.Thread(target=_activate_after_write, args=(local_sub_path,), daemon=True).start()
                except Exception: pass
                return
            else:
                # Metadata obtained below gets one direct attempt; never recursively extract again.
                if result.get('_subtitle_module_attempted') or not allow_downloader:
                    if not allow_downloader:
                        self.logger.info('SUBTITLES UNAVAILABLE source=server; local yt-dlp disabled')
                    return
                if not self._subtitle_request_current(videoId, result):
                    return
                if auto_translate or force_downloader:
                    try:
                        out_tmpl = os.path.join(vid_dir, '%(id)s.%(ext)s')
                        yt_dlp_mod = _get_yt_dlp(self.logger)
                        if yt_dlp_mod is not None:
                            # --- Původní výběr před sjednocením klientů (2026-10-27):
                            # clients_list = [c.strip() for c in self._ytdlp_player_clients.split(",") if c.strip()]
                            # if not clients_list: clients_list = ["tv"]
                            # --- Použít stejnou kompatibilní volbu jako pro video.
                            clients_list = self._get_player_clients()

                            ydl_opts = {
                                'skip_download': True,
                                'writesubtitles': True,
                                'writeautomaticsub': True,
                                # Original [target_lang, 'en'] missed cs-en/manual translations.
                                'subtitleslangs': ([target_lang, target_lang + '-.*'] if auto_translate else [target_lang])
                                                  + (['en'] if english_fallback and auto_translate else []),
                                'subtitlesformat': 'vtt',
                                'outtmpl': out_tmpl,
                                'quiet': True,
                                'no_warnings': True,
                                'ignoreerrors': True,
                                'ignore_no_formats_error': True,
                                'extractor_args': {"youtube": {"player_client": clients_list}}
                            }
                            if os.path.exists(cookie_path):
                                ydl_opts['cookiefile'] = cookie_path

                            if self._js_enabled:
                                js_dict = self._get_js_runtimes_dict()
                                if js_dict or self._js_runtime != 'auto':

                                    # --- YT-DLP modul vyžaduje přímo slovník konfigurací {runtime: {config}}
                                    #
                                    # ydl_opts["js_runtimes"] = [f"{k}:{v}" for k, v in js_dict.items()]

                                    ydl_opts["js_runtimes"] = js_dict
                                    if self._ytdlp_remote_components:
                                        ydl_opts["remote_components"] = ["ejs:github"]

                            if not self._js_enabled:
                                ydl_opts['js_runtimes'] = {}
                            try:
                                self.logger.info("INFO  ::  ATTEMPTING TO DOWNLOAD SUBTITLES VIA YT-DLP PYTHON MODULE")
                                with yt_dlp_mod.YoutubeDL(ydl_opts) as ydl:
                                    # Reuse extracted track URLs before downloading/re-extracting.
                                    # This also lets us correct target-first translation URLs.
                                    metadata = ydl.extract_info(f"https://www.youtube.com/watch?v={videoId}", download=False)
                                    if isinstance(metadata, dict):
                                        metadata = dict(metadata, **{k: v for k, v in result.items() if k.startswith('_subtitle_')})
                                        metadata.update(_subtitle_module_attempted=True, _subtitle_origin='youtube', url=result.get('url'))
                                        self._process_and_clean_subtitles(metadata, videoId, cookie_path,
                                                                          auto_translate, target_lang, retention_hours,
                                                                          allow_downloader=False, english_fallback=english_fallback)
                                        if any(os.path.isfile(track.get('url', ''))
                                               for tracks in metadata.get('subtitles', {}).values() for track in tracks):
                                            result['subtitles'] = metadata.get('subtitles', {})
                                            result['automatic_captions'] = {}
                                            return
                                    if not self._subtitle_request_current(videoId, result): return
                                    ydl.download([f"https://www.youtube.com/watch?v={videoId}"])
                            except Exception as e:
                                self.logger.error(f"ERROR  ::  YT-DLP MODULE SUBTITLE DOWNLOAD FAILED  [ {e} ]")
                        else:
                            is_flatpak = os.path.exists('/.flatpak-info')
                            cmd = []
                            if is_flatpak:
                                cmd.extend(['/usr/bin/flatpak-spawn', '--host', '/usr/bin/yt-dlp'])
                            else:
                                cmd.append('yt-dlp')

                            cmd.extend(['--no-config', '--ignore-errors'])
                            if not self._js_enabled or self._js_runtime != 'auto':
                                cmd.append('--no-js-runtimes')
                            if os.path.exists(cookie_path):
                                cmd.extend(['--cookies', cookie_path])

                            # Include translated manual caption keys such as cs-en.
                            sub_langs = ','.join([target_lang] + ([target_lang + '-.*'] if auto_translate else [])
                                                 + (['en'] if english_fallback and auto_translate else []))

                            # --- Původní výběr před sjednocením klientů (2026-10-27):
                            # clients_list = [c.strip() for c in self._ytdlp_player_clients.split(",") if c.strip()]
                            # if not clients_list: clients_list = ["tv"]
                            # --- Také CLI titulky musí použít klienty jako video.
                            clients_list = self._get_player_clients()
                            client_arg = ",".join(clients_list)

                            cmd.extend([
                                '--skip-download',
                                '--write-auto-sub',
                                '--write-subs',
                                '--sub-lang', sub_langs,
                                '--sub-format', 'vtt',
                                '--extractor-args', f'youtube:player_client={client_arg}',
                                '-o', out_tmpl
                            ])

                            js_dict = self._get_js_runtimes_dict() if self._js_enabled else {}
                            if js_dict or not self._js_enabled or self._js_runtime != 'auto':
                                if '--no-js-runtimes' not in cmd:
                                    cmd.append('--no-js-runtimes')
                            for runtime, info in js_dict.items():
                                cmd.extend(['--js-runtimes', f"{runtime}:{info['path']}"])
                            if js_dict and self._ytdlp_remote_components:
                                cmd.extend(['--remote-components', 'ejs:github'])

                            cmd.append(f"https://www.youtube.com/watch?v={videoId}")

                            self.logger.info(f"INFO  ::  DOWNLOADING SUBTITLES VIA CLI  [ {' '.join(cmd)} ]")
                            try:
                                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
                            except Exception as e:
                                self.logger.error(f"ERROR  ::  CLI SUBTITLE DOWNLOAD FAILED : {e}")

                        if not self._subtitle_request_current(videoId, result): return
                        if not xbmcvfs.exists(vid_dir): xbmcvfs.mkdirs(vid_dir)

                        local_files = [f for f in os.listdir(vid_dir) if f.endswith('.vtt') and f != os.path.basename(local_sub_path)]
                        chosen = None
                        caption_language = target_lang

                        for f in local_files:
                            if f".{target_lang}." in f or f".{target_lang}-" in f:
                                declared = self._vtt_file_language(os.path.join(vid_dir, f))
                                translated_name = f".{target_lang}-" in f
                                # Filenames such as cs-en are not proof of actual Czech content.
                                if declared == target_lang.split('-')[0].lower() or (declared is None and not translated_name):
                                    chosen = f
                                    break
                        if not chosen and local_files and english_fallback and auto_translate:
                            # Preserve an English fallback honestly; never relabel it CS - AUTO.
                            for f in local_files:
                                declared = self._vtt_file_language(os.path.join(vid_dir, f))
                                if declared == 'en' or (declared is None and '.en.' in f):
                                    chosen = f
                                    break
                            if chosen:
                                caption_language = 'en'
                                lang_upper = 'EN'
                                local_sub_path = os.path.join(vid_dir, 'EN - FALLBACK.vtt')

                        if chosen:
                            src = os.path.join(vid_dir, chosen)
                            try:
                                os.replace(src, local_sub_path)
                                self._clean_vtt_file(local_sub_path)
                            except: pass

                        for f in local_files:
                            if f != chosen:
                                try: os.remove(os.path.join(vid_dir, f))
                                except: pass

                        if xbmcvfs.exists(local_sub_path):
                            result['subtitles'] = {caption_language: [{'url': local_sub_path, 'ext': 'vtt', 'name': f"{lang_upper} - AUTO"}]}
                            result['automatic_captions'] = {}
                            self.logger.info(f"SUBTITLES SAVED source=youtube language={caption_language}")

                            try:
                                def _activate_after_write2(path):
                                    try:
                                        full = xbmcvfs.translatePath(path)
                                        for _ in range(30):
                                            if not self._subtitle_request_current(videoId, result): return
                                            if self._subtitle_player_ready(videoId, result):
                                                time.sleep(0.25)
                                                if not self._subtitle_player_ready(videoId, result): continue
                                                try: xbmc.Player().setSubtitles(full)
                                                except: pass
                                                try: xbmc.Player().showSubtitles(True)
                                                except: pass

                                                try:
                                                    resp = xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "method": "Player.GetActivePlayers", "id": 1}))
                                                    players = json.loads(resp).get('result', [])
                                                    if players:
                                                        pid = players[0].get('playerid')
                                                        xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "method": "Player.AddSubtitle", "params": {"playerid": pid, "subtitle": full}, "id": 1}))
                                                except: pass
                                                return
                                            time.sleep(0.5)
                                    except: pass
                                threading.Thread(target=_activate_after_write2, args=(local_sub_path,), daemon=True).start()
                            except Exception: pass
                            return
                    except Exception as e:
                        self.logger.error(f"ERROR  ::  SUBTITLE DOWNLOAD FALLBACK FAILED : {e}")
        except Exception as e:
            self.logger.error(f"ERROR  ::  FAST PYTHON SUBTITLE FETCH FAILED : {e}")


    # --- Original signature: def video(self, videoId, use_dash=None, quality=None, **kwargs)
    def video(self, videoId, use_dash=None, quality=None, use_service=None, **kwargs):
        self._active_video_id = videoId
        if use_dash is None: use_dash = self._use_dash
        if quality is None and self._prompt_quality: quality = self._select_quality_interactive()

        format_selector = self._build_format_selector(quality)
        if not use_dash and quality != 'custom':
            # A progressive route needs one muxed file, not an unmerged video+audio pair.
            limit = self._height_limit(quality)
            format_selector = ('worst' if quality == 'worst' else 'best')
            if limit:
                format_selector += f'[height<={limit}]'
            if self._disable_opus_hls:
                format_selector += '[acodec!=opus]'
        # --- Původní výběr před opravou nekompatibilní kombinace (2026-10-27):
        # clients_list = [c.strip() for c in self._ytdlp_player_clients.split(",") if c.strip()]
        # if not clients_list: clients_list = ["tv"]
        # --- Sdílený výběr klientů pro službu, lokální fallback i titulky.
        clients_list = self._get_player_clients()

        subtitle_source = _subtitle_source()
        if subtitle_source != 'off':
            retention_hours = _get_setting("subtitles.retention_hours", int, 24)
            sub_dir = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/SUBTITLES/')
            try:
                if not xbmcvfs.exists(sub_dir): xbmcvfs.mkdirs(sub_dir)
                self._cleanup_old_subtitles(sub_dir, retention_hours)
                vid_dir = os.path.join(sub_dir, videoId)
                if xbmcvfs.exists(vid_dir):
                    for f in os.listdir(vid_dir):
                        if f.endswith(".vtt"): os.remove(os.path.join(vid_dir, f))
                for f in os.listdir(sub_dir):
                    if f.startswith(videoId) and f.endswith(".vtt"): os.remove(os.path.join(sub_dir, f))
            except Exception:
                pass

        custom_cookie_path = _get_setting("auth.youtube_cookies", str, "")
        default_cookie_path = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/COOKIES/cookies.txt')
        # Original path check did not translate special:// paths.
        cookie_path = self._cookie_file()

        ydl_opts = {
            'format': format_selector,
            'quiet': True,
            'no_warnings': True,
            'extractor_args': {"youtube": {"player_client": clients_list}},
            'writesubtitles': subtitle_source != 'off',
            'writeautomaticsub': subtitle_source != 'off',
        }
        if subtitle_source != 'off':
            target_lang = _get_setting("subtitles.target_lang", str, "cs") or "cs"
            ydl_opts['subtitleslangs'] = [target_lang, 'en']

        if os.path.exists(cookie_path):
            ydl_opts["cookiefile"] = cookie_path
            self.logger.info(f"INFO  ::  COOKIES DETECTED - BYPASSING RESTRICTIONS  [ {cookie_path} ]")

        if self._js_enabled:
            js_dict = self._get_js_runtimes_dict()
            if js_dict or self._js_runtime != 'auto':

                # --- YT-DLP modul vyžaduje slovník konfigurací {runtime: {config}}
                #
                # ydl_opts["js_runtimes"] = [f"{k}:{v}" for k, v in js_dict.items()]

                ydl_opts["js_runtimes"] = js_dict
                if self._ytdlp_remote_components: ydl_opts["remote_components"] = ["ejs:github"]

        if not self._js_enabled:
            ydl_opts['js_runtimes'] = {}
        if self._prefer_hls:
            ydl_opts['format_sort'] = ['proto:m3u8']
        if not use_dash: ydl_opts["NETWORKING_VIDEOPLAYBACK_USE_DASH"] = False

        # Original condition: if not self._ytdlp_local_mode:
        if use_service is None:
            use_service = not self._ytdlp_local_mode
        if use_service:
            if addonIsEnabled(self.__service_id__):
                # --- Původní blok před opravou service.yt-dlp API (2026-10-27):
                # client = Client(self.__service_id__)
                # result = client.video(f"https://www.youtube.com/watch?v={videoId}", **ydl_opts)

                # --- Konfigurace extraktoru patří do params; běžné kwargs služba
                # předává až generátoru manifestu. Zachováme všechny volby titulků
                # i původní asynchronní stažení/čištění/aktivaci níže.
                # --- Původní volání před doplněním fallbacku při chybě IPC:
                # client = Client(self.__service_id__)
                # result = client.video(f"https://www.youtube.com/watch?v={videoId}", params=ydl_opts)

                # --- Výjimka služby (např. chyba manifestu) nesmí obejít lokální
                # extrakci a její původní asynchronní zpracování titulků níže.
                try:
                    client = Client(self.__service_id__)
                    result = client.video(f"https://www.youtube.com/watch?v={videoId}", params=ydl_opts)
                except RequestError:
                    self.logger.warning("WARNING  ::  YT-DLP SERVICE REQUEST FAILED - TRYING LOCAL EXTRACTION")
                    result = None
                if result:
                    if "video_id" not in result and "id" in result: result["video_id"] = result["id"]

                    if use_dash and self._dash_fallback and DASH_BUILDER_AVAILABLE:
                        try:
                            if isinstance(result, dict):
                                need_build = self._force_dash_builder or (result.get('manifestType') != 'mpd')
                                if need_build:
                                    dash_url = self._build_dash_from_formats(result, quality)
                                    if dash_url:
                                        result['url'] = dash_url
                                        result['manifestType'] = 'mpd'
                                        result['mimeType'] = 'application/dash+xml'
                        except Exception: pass

                    # Original worker + YtDlpVideo(result): now one shared asynchronous subtitle path.
                    return self._playable_result(result, videoId)

        yt_dlp = _get_yt_dlp(self.logger)

        if yt_dlp is None:
            okDialog("ERROR  ::  YT-DLP NENÍ LOKÁLNĚ DOSTUPNÝ - ZKONTROLUJTE ZÁVISLOSTI ADDONU")
            return None

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                result = ydl.extract_info(f"https://www.youtube.com/watch?v={videoId}", download=False)
        except Exception as e:
            self.logger.error(f"ERROR  ::  LOCAL YT-DLP EXTRACTION FAILED  [ {e} ]")
            return None

        if result:
            if "video_id" not in result and "id" in result: result["video_id"] = result["id"]
            selected_muxed = (result.get('url') and result.get('vcodec', 'none') != 'none'
                              and result.get('acodec', 'none') != 'none')
            if selected_muxed:
                result.setdefault('manifestType', None)
                result.setdefault('mimeType', 'video/' + result.get('ext', 'mp4'))
            # Original condition: self._dash_fallback and DASH_BUILDER_AVAILABLE
            if use_dash and DASH_BUILDER_AVAILABLE and not selected_muxed:
                try:
                    if isinstance(result, dict):
                        need_build = self._force_dash_builder or (result.get('manifestType') != 'mpd')
                        if need_build:
                            dash_url = self._build_dash_from_formats(result, quality)
                            if dash_url:
                                result['url'] = dash_url
                                result['manifestType'] = 'mpd'
                                result['mimeType'] = 'application/dash+xml'
                except Exception: pass

            if not result.get('url'):
                self.logger.warning('LOCAL EXTRACTION HAS NO PLAYABLE URL OR MANIFEST')
                return None
            # Original worker + YtDlpVideo(result): shared with the fast server path.
            return self._playable_result(result, videoId)

        return None


    def playlist_fallback(self, playlistId, page_index=0, limit=25):
        yt_dlp = _get_yt_dlp(self.logger)
        if yt_dlp is None: return None

        self.logger.info(f"INFO  ::  EXECUTING YT-DLP FLAT-PLAYLIST EXTRACTION FOR  [ {playlistId} ] - [ PAGE : {page_index}  |  LIMIT : {limit} ]")

        ydl_opts = {
            'extract_flat': True, 'quiet': True, 'no_warnings': True,
            'playliststart': page_index + 1, 'playlistend': page_index + limit,
        }

        custom_cookie_path = _get_setting("auth.youtube_cookies", str, "")
        default_cookie_path = xbmcvfs.translatePath('special://masterprofile/DATA--TUBE/COOKIES/cookies.txt')
        # Original path check did not translate special:// paths.
        cookie_path = self._cookie_file()

        if os.path.exists(cookie_path): ydl_opts["cookiefile"] = cookie_path

        if self._js_enabled:
            js_dict = self._get_js_runtimes_dict()
            if js_dict or self._js_runtime != 'auto':

                # --- YT-DLP modul vyžaduje slovník konfigurací {runtime: {config}}
                #
                # ydl_opts["js_runtimes"] = [f"{k}:{v}" for k, v in js_dict.items()]

                ydl_opts["js_runtimes"] = js_dict
                if self._ytdlp_remote_components: ydl_opts["remote_components"] = ["ejs:github"]

        else:
            ydl_opts['js_runtimes'] = {}

        url = f"https://www.youtube.com/playlist?list={playlistId}"

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)

            if not info or 'entries' not in info: return None

            invidious_playlist = {
                "title": info.get("title", "YouTube Playlist (yt-dlp)"), "playlistId": playlistId,
                "author": info.get("uploader", ""), "description": info.get("description", ""),
                "videoCount": info.get("playlist_count", 0), "videos": []
            }

            for idx, entry in enumerate(info['entries']):
                if not entry: continue
                video_id = entry.get('id')
                if not video_id or entry.get('title') == '[Private video]': continue

                high_thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
                if entry.get('thumbnails'): high_thumb = entry['thumbnails'][-1].get('url', high_thumb)

                v_obj = {
                    "title": entry.get("title", "Unknown Title"), "videoId": video_id,
                    "author": entry.get("uploader", ""), "authorId": entry.get("channel_id", ""),
                    "lengthSeconds": entry.get("duration", 0), "index": page_index + idx,
                    "videoThumbnails": [{"url": high_thumb, "quality": "high"}]
                }
                invidious_playlist["videos"].append(v_obj)

            return invidious_playlist

        except Exception as e: self.logger.error(f"ERROR  ::  YT-DLP FALLBACK FAILED : {e}")
        return None
