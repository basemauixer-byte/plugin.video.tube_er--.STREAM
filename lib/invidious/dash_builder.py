# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: dash_builder.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
#
#    DASH MPD MANIFEST BUILDER   :   Builder for adaptive streaming
#
#    INTEGROVÁNO Z     [ script.yatse.kodi ]   pro potřeby   [ tube_er ]
#
###############################################################################

import struct

import xbmc


from xml.etree.ElementTree import (
    ElementTree,
    SubElement,
    Element
)

from http.server import (
    BaseHTTPRequestHandler,
    HTTPServer
)

from threading import (
    Thread,
    Lock
)

from time import (
    monotonic
)

from uuid import (
    uuid4
)

from io import (
    BytesIO
)





try:
    import requests as _requests
except ImportError:
    _requests = None





DASH_HTTPD_IDLE_TIMEOUT_SECONDS = 120



_HTTPD_STATE_LOCK = Lock()
_HTTPD = None
_HTTPD_THREAD = None
_MANIFESTS = {}
_LATEST_MANIFEST_ID = None
_RANGE_REQUEST_TIMEOUT_SECONDS = 20




def _webm_decode_int(byte):
    if byte >= 128:
        return 1, byte & 0b1111111
    elif byte >= 64:
        return 2, byte & 0b111111
    elif byte >= 32:
        return 3, byte & 0b11111
    elif byte >= 16:
        return 4, byte & 0b1111
    elif byte >= 8:
        return 5, byte & 0b111
    elif byte >= 4:
        return 6, byte & 0b11
    elif byte >= 2:
        return 7, byte & 0b1
    return 8, 0



def _webm_find_init_and_index_ranges(r):
    init_range = (0, 0)
    index_range = (0, 0)
    
    signature = struct.unpack('>I', r.content[0:4])[0]
    if signature != 0x1A45DFA3:
        return init_range, index_range
    
    offset = 5
    while offset < len(r.content) - 16:
        id_len, _ = _webm_decode_int(r.content[offset])
        id = int.from_bytes(r.content[offset:offset+id_len], byteorder='big', signed=False)
        
        size_len, sz = _webm_decode_int(r.content[offset+id_len])
        size_bytes = bytearray() + sz.to_bytes(1, 'big')
        begin = offset + id_len + 1
        end = offset + id_len + size_len
        size_bytes += r.content[begin:end]
        size = int.from_bytes(size_bytes, byteorder='big', signed=False)
        
        if id == 0x1C53BB6B:
            init_range = (0, offset - 1)
            index_range = (offset, offset + id_len + size_len + size - 1)
            break
        
        if id == 0x18538067:
            offset += id_len + size_len
        else:
            offset += id_len + size_len + size
    
    return init_range, index_range



def _mp4_find_init_and_index_ranges(r):
    init_range = (0, 0)
    index_range = (0, 0)
    offset = 0
    while offset < len(r.content) - 8:
        box_size = max(struct.unpack('>I', r.content[offset:offset + 4])[0], 8)
        box_type = struct.unpack('4s', r.content[offset + 4:offset + 8])[0]
        if box_type == b"sidx":
            init_range = (0, offset - 1)
            index_range = (offset, offset + box_size - 1)
            break
        offset = offset + box_size
    return init_range, index_range



# --- Original header downloader before fast playback (kept for rollback):
# def find_init_and_index_ranges(format_info):
# 
#     size = 2048
#     url = format_info.get('url', '')
#     container = format_info.get('container', '')
# 
#     try:
#         if _requests is None:
#             xbmc.log("[ DASH BUILDER ] ERROR: Knihovna 'requests' neni k dispozici !", xbmc.LOGERROR)
#             return (0, 0), (0, 0)
# 
#         headers = format_info.get('http_headers', {}).copy()
#         headers['Range'] = 'bytes=0-' + str(size - 1)
# 
#         xbmc.log(f"[ DASH BUILDER ] Pokus o stazeni hlavicek videa  ( User-Agent : {headers.get('User-Agent', 'Zadny')})", xbmc.LOGINFO)
# 
#         r = _requests.get(url, headers=headers, timeout=_RANGE_REQUEST_TIMEOUT_SECONDS)
#         r.raise_for_status()
# 
#         xbmc.log(f"[ DASH BUILDER ] Hlavicky USPESNE stazeny  (Status : {r.status_code}, Delka : {len(r.content)})", xbmc.LOGINFO)
# 
#         if container == 'webm_dash':
#             return _webm_find_init_and_index_ranges(r)
#         return _mp4_find_init_and_index_ranges(r)
# 
#     except Exception as e:
#         xbmc.log(f"[ DASH BUILDER ] CHYBA PRI STAHOVANI HLAVICEK : {e}", xbmc.LOGERROR)
#         return (0, 0), (0, 0)

def find_init_and_index_ranges(format_info):
    # Prefer ranges already supplied by the API/extractor: no media requests.
    def valid(value):
        try:
            return (int(value['start']), int(value['end'])) if 0 <= int(value['start']) <= int(value['end']) else None
        except (KeyError, TypeError, ValueError):
            return None

    init_range = valid(format_info.get('initRange'))
    index_range = valid(format_info.get('indexRange'))
    if init_range and index_range:
        return init_range, index_range
    if _requests is None:
        raise ValueError('No range metadata or HTTP client')
    from types import SimpleNamespace
    # Bound both time and bytes even if a server ignores Range and returns 200.
    for size in (4096, 65536):
        headers = dict(format_info.get('http_headers') or {})
        headers['Range'] = f'bytes=0-{size - 1}'
        with _requests.get(format_info['url'], headers=headers, timeout=(2, 3), stream=True) as response:
            response.raise_for_status()
            prefix = SimpleNamespace(content=response.raw.read(size, decode_content=True))
        if format_info.get('container') == 'webm_dash':
            found = _webm_find_init_and_index_ranges(prefix)
        else:
            found = _mp4_find_init_and_index_ranges(prefix)
        if found[0][1] > 0 and found[1][1] > 0:
            return found
    raise ValueError('No usable initialization/index range')


def _iso8601_duration(secs):
    m, s = divmod(secs, 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    return "P{}DT{}H{}M{}S".format(int(d), int(h), int(m), s)



class Manifest:
    def __init__(self, duration):

        self.mpd = Element('MPD')
        self.mpd.set('xmlns', 'urn:mpeg:dash:schema:mpd:2011')
        self.mpd.set('profiles', 'urn:mpeg:dash:profile:isoff-main:2011')
        self.mpd.set('type', 'static')
        self.mpd.set('xmlns:xsi', 'http://www.w3.org/2001/XMLSchema-instance')
        self.mpd.set('xsi:schemaLocation', 'urn:mpeg:dash:schema:MPD:2011 DASH-MPD.xsd')
        self.mpd.set('minBufferTime', _iso8601_duration(1.5))
        self.mpd.set('mediaPresentationDuration', _iso8601_duration(duration))
        
        self.period = SubElement(self.mpd, 'Period')
        
        self.audio_set = SubElement(self.period, 'AdaptationSet')
        self.audio_set.set('id', '0')
        self.audio_set.set('subsegmentAlignment', 'true')
        self.audio_set.set('contentType', 'audio')
        
        self.audio_set_role = SubElement(self.audio_set, 'Role')
        self.audio_set_role.set('schemeIdUri', 'urn:mpeg:DASH:role:2011')
        self.audio_set_role.set('value', 'main')
        
        self.video_set = SubElement(self.period, 'AdaptationSet')
        self.video_set.set('id', '1')
        self.video_set.set('subsegmentAlignment', 'true')
        self.video_set.set('contentType', 'video')
        
        self.video_set_role = SubElement(self.video_set, 'Role')
        self.video_set_role.set('schemeIdUri', 'urn:mpeg:DASH:role:2011')
        self.video_set_role.set('value', 'main')
        
        self.tree = ElementTree(self.mpd)



    def add_audio_format(self, format_info):
        # Validate ranges before adding a Representation; failed probes leave no partial XML.
        init_range, idx_range = find_init_and_index_ranges(format_info)
        rep = SubElement(self.audio_set, 'Representation')
        rep.set('id', format_info.get('format_id', 'audio').split('-', 1)[0])
        rep.set('codecs', format_info.get('acodec', 'mp4a.40.2'))
        rep.set('audioSamplingRate', str(format_info.get('asr', 44100)))
        rep.set('startWithSAP', '1')

        # --- FIX: Mime-Type pro InputStream Adaptive  ( Kodi 22 striktně odmítá audio/m4a )

        mime_ext = format_info.get('ext', 'mp4')
        if mime_ext == 'm4a':
            mime_ext = 'mp4'
        rep.set('mimeType', f"audio/{mime_ext}")

        kbps = format_info.get('tbr', format_info.get('abr'))
        if kbps is not None:
            rep.set('bandwidth', str(int(kbps * 1000)))

        channels = format_info.get('audio_channels', 2)
        audio_channels = SubElement(rep, 'AudioChannelConfiguration')
        audio_channels.set('schemeIdUri', 'urn:mpeg:dash:23003:3:audio_channel_configuration:2011')
        audio_channels.set('value', str(channels))

        url = format_info.get('url', '')
        base_url = SubElement(rep, 'BaseURL')
        base_url.text = url

        # --- FIX: Předáváme celé format_info místo pouhé url

        # Ranges were obtained before constructing this representation.
        if idx_range[1] > 0:
            segment_base = SubElement(rep, 'SegmentBase')
            segment_base.set('indexRange', '{}-{}'.format(idx_range[0], idx_range[1]))
            segment_base.set('timescale', '1000')

            if init_range[1] > 0:
                init = SubElement(segment_base, 'Initialization')
                init.set('range', '{}-{}'.format(init_range[0], init_range[1]))



    def add_video_format(self, format_info):
        # Validate ranges before adding a Representation; failed probes leave no partial XML.
        init_range, idx_range = find_init_and_index_ranges(format_info)
        rep = SubElement(self.video_set, 'Representation')
        rep.set('id', format_info.get('format_id', 'video').split('-', 1)[0])
        rep.set('codecs', format_info.get('vcodec', 'avc1'))
        rep.set('startWithSAP', '1')
        rep.set('maxPlayoutRate', '1')

        fps = format_info.get('fps', 30)
        rep.set('frameRate', str(fps))

        width = format_info.get('width', 1920)
        height = format_info.get('height', 1080)
        rep.set('width', str(width))
        rep.set('height', str(height))

        # --- FIX: Mime-Type  ( pro jistotu u videa měníme m4v na mp4 )

        mime_ext = format_info.get('ext', 'mp4')
        if mime_ext == 'm4v':
            mime_ext = 'mp4'
        rep.set('mimeType', f"video/{mime_ext}")

        kbps = format_info.get('tbr', format_info.get('vbr'))
        if kbps is not None:
            rep.set('bandwidth', str(int(kbps * 1000)))

        url = format_info.get('url', '')
        base_url = SubElement(rep, 'BaseURL')
        base_url.text = url

        # --- FIX: Předáváme celé format_info místo pouhé url

        # Ranges were obtained before constructing this representation.
        if idx_range[1] > 0:
            segment_base = SubElement(rep, 'SegmentBase')
            segment_base.set('indexRange', '{}-{}'.format(idx_range[0], idx_range[1]))
            segment_base.set('timescale', '1000')

            if init_range[1] > 0:
                init = SubElement(segment_base, 'Initialization')
                init.set('range', '{}-{}'.format(init_range[0], init_range[1]))



    def emit(self):
        try:
            from xml.etree.ElementTree import indent
            indent(self.tree)
        except Exception:
            pass
        f = BytesIO()
        self.tree.write(f, encoding='utf-8', xml_declaration=True)
        return f.getvalue()



class HttpHandler(BaseHTTPRequestHandler):

    def log_message(self, _format, *_args):
        return


    def _resolve_manifest_payload(self):
        path = self.path.split('?', 1)[0]
        if path == '/manifest.mpd':
            with _HTTPD_STATE_LOCK:
                manifest_id = _LATEST_MANIFEST_ID
        elif path.startswith('/manifest/') and path.endswith('.mpd'):
            manifest_id = path[len('/manifest/'):-len('.mpd')]
        else:
            manifest_id = None
        
        if not manifest_id:
            return None
        
        with _HTTPD_STATE_LOCK:
            entry = _MANIFESTS.get(manifest_id)
            if entry is None:
                return None
            refresh_manifest = entry.get('refresh_manifest')
            refreshed_at = entry.get('refreshed_at', 0)
        
        now = monotonic()
        refreshed_payload = None
        should_refresh = (
            refresh_manifest is not None
            and now - refreshed_at >= DASH_HTTPD_IDLE_TIMEOUT_SECONDS
        )
        if should_refresh:
            try:
                refreshed = refresh_manifest()
            except Exception:
                refreshed = None
            if refreshed is not None:
                refreshed_payload = bytes(refreshed)
        
        with _HTTPD_STATE_LOCK:
            entry = _MANIFESTS.get(manifest_id)
            if entry is None:
                return None
            
            if refreshed_payload is not None:
                entry['manifest'] = refreshed_payload
                entry['refreshed_at'] = now
            
            entry['last_access_at'] = now
            return entry.get('manifest')



    def do_HEAD(self):
        payload = self._resolve_manifest_payload()
        if payload is None:
            self.send_response(404, 'Not Found')
            self.end_headers()
            return
        
        self.send_response(200, 'OK')
        self.send_header('Content-type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()



    def do_GET(self):
        payload = self._resolve_manifest_payload()
        if payload is None:
            self.send_response(404, 'Not Found')
            self.end_headers()
            return
        
        self.send_response(200, 'OK')
        self.send_header('Content-type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)



def _handle_request(httpd):
    # Original infinite handle_request loop could not stop with the addon.
    # Use the standard stoppable loop; shutdown() is called from service.__stop__.
    httpd.serve_forever(poll_interval=0.2)


def stop_httpd():
    global _HTTPD, _HTTPD_THREAD, _LATEST_MANIFEST_ID
    with _HTTPD_STATE_LOCK:
        server, thread = _HTTPD, _HTTPD_THREAD
        _HTTPD = _HTTPD_THREAD = _LATEST_MANIFEST_ID = None
        _MANIFESTS.clear()
    if server is not None:
        server.shutdown()
        server.server_close()
    if thread is not None:
        thread.join(timeout=2)



def _ensure_httpd_started():
    global _HTTPD, _HTTPD_THREAD
    with _HTTPD_STATE_LOCK:
        if _HTTPD is not None:
            return _HTTPD
        
        server_address = ('127.0.0.1', 0)
        httpd = HTTPServer(server_address, HttpHandler)
        httpd.timeout = 1
        httpd.handle_timeout = lambda: None
        
        thread = Thread(target=_handle_request, args=(httpd,))
        thread.daemon = True
        thread.start()
        
        _HTTPD = httpd
        _HTTPD_THREAD = thread
        return _HTTPD



def _register_manifest(manifest, refresh_manifest=None):
    global _LATEST_MANIFEST_ID
    manifest_id = uuid4().hex
    with _HTTPD_STATE_LOCK:
        _MANIFESTS[manifest_id] = {
            'manifest': bytes(manifest),
            'refresh_manifest': refresh_manifest,
            'refreshed_at': monotonic(),
            'last_access_at': monotonic(),
        }
        _LATEST_MANIFEST_ID = manifest_id
    return manifest_id



def start_httpd(manifest, refresh_manifest=None):
    httpd = _ensure_httpd_started()
    manifest_id = _register_manifest(manifest, refresh_manifest=refresh_manifest)
    return "http://127.0.0.1:{}/manifest/{}.mpd".format(httpd.server_port, manifest_id)



def build_dash_manifest(duration, dash_video, dash_audio):

    """
    DASH :: MANIFEST
    -- Build DASH MPD manifest from video and audio streams.
    """

    if not dash_video and not dash_audio:
        return None
    
    builder = Manifest(duration)
    
    for fvideo in dash_video:
        try:
            builder.add_video_format(fvideo)
        except Exception:
            pass
    
    for faudio in dash_audio:
        try:
            builder.add_audio_format(faudio)
        except Exception:
            pass
    
    if not builder.video_set.findall('Representation'):
        return None
    if dash_audio and not builder.audio_set.findall('Representation'):
        return None
    try:
        manifest = builder.emit()
        manifest_url = start_httpd(manifest)
        return manifest_url
    except Exception:
        return None



def build_dash_manifest_with_refresh(duration, dash_video, dash_audio, refresh_callback):

    """
    DASH :: MANIFEST REFRESH
    -- Build DASH manifest with automatic refresh capability.
    """

    if not dash_video and not dash_audio:
        return None
    
    builder = Manifest(duration)
    
    for fvideo in dash_video:
        try:
            builder.add_video_format(fvideo)
        except Exception:
            pass
    
    for faudio in dash_audio:
        try:
            builder.add_audio_format(faudio)
        except Exception:
            pass
    
    if not builder.video_set.findall('Representation'):
        return None
    if dash_audio and not builder.audio_set.findall('Representation'):
        return None
    try:
        manifest = builder.emit()
        manifest_url = start_httpd(manifest, refresh_manifest=refresh_callback)
        return manifest_url
    except Exception:
        return None



def is_dash_format(format_info):

    """
    DASH :: MANIFEST CHECK
    -- Check if format is DASH  ( mp4_dash, webm_dash, m4a_dash ).
    """

    container = format_info.get('container', '')
    return container in ['mp4_dash', 'webm_dash', 'm4a_dash']



# --- Original selector before explicit codec/resolution selection:
# def select_dash_formats(formats, maxheight=1080):
# 
#     """
#     DASH :: SELECT FORMAT
#     -- Select DASH video and audio formats within max-height limit.
#     """
# 
#     dash_video = []
#     dash_audio = []
#     
#     for fmt in formats:
#         vcodec = fmt.get('vcodec', 'none')
#         acodec = fmt.get('acodec', 'none')
#         container = fmt.get('container', '')
#         
#         if vcodec != 'none' and acodec == 'none' and container in ['mp4_dash', 'webm_dash']:
#             height = fmt.get('height', 0)
#             if height <= maxheight:
#                 dash_video.append(fmt)
#         
#         if acodec != 'none' and vcodec == 'none' and container in ['m4a_dash', 'webm_dash']:
#             dash_audio.append(fmt)
#     
#     dash_audio = dash_audio[-1:] if len(dash_audio) > 1 else dash_audio
#     
#     return dash_video, dash_audio

def select_dash_formats(formats, maxheight=0):
    videos = {}
    audio = []
    for fmt in formats:
        vcodec, acodec = fmt.get('vcodec', 'none'), fmt.get('acodec', 'none')
        if not fmt.get('url') or not is_dash_format(fmt):
            continue
        if vcodec != 'none' and acodec == 'none':
            height = fmt.get('height') or 0
            if not height or (maxheight and height > maxheight):
                continue
            key = (height, fmt.get('fps') or 0)
            current = videos.get(key)
            score = (vcodec.startswith('avc1'), fmt.get('tbr') or fmt.get('vbr') or 0)
            current_score = ((current.get('vcodec', '').startswith('avc1'), current.get('tbr') or current.get('vbr') or 0)
                             if current else None)
            if current_score is None or score > current_score:
                videos[key] = fmt
        elif vcodec == 'none' and acodec != 'none':
            audio.append(fmt)
    audio.sort(key=lambda f: (f.get('language_preference') or 0, f.get('abr') or f.get('tbr') or 0))
    return [videos[key] for key in sorted(videos)], audio[-1:]


def _reset_httpd_state():

    """
    HTTPD :: RESET
    -- Reset HTTP server state - for testing.
    """

    global _HTTPD, _HTTPD_THREAD, _MANIFESTS, _LATEST_MANIFEST_ID

    with _HTTPD_STATE_LOCK:
        _HTTPD = None
        _HTTPD_THREAD = None
        _MANIFESTS = {}
        _LATEST_MANIFEST_ID = None
