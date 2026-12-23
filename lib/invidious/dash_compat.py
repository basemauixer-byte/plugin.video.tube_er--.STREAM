#!/usr/bin/env python3

# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: dash_compat.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
###############################################################################

import logging

import urllib.error
import urllib.request


from urllib.parse import (
    parse_qs,
    unquote
)

from http.server import (
    BaseHTTPRequestHandler,
    HTTPServer
)

from threading import (
    Thread,
    Lock
)

from uuid import (
    uuid4
)





"""
DASH :: COMPATIBILITY SHIM
-- Minimal dash_compat shim used for integration testing.
-- This module intentionally provides a tiny HTTP server that serves MPD
-- manifests from memory. It avoids complex proxy/Range logic until we can
-- reintroduce it incrementally and safely.
"""



logger = logging.getLogger('dash_compat')
if not logger.handlers:
    fh = logging.FileHandler('/tmp/dash_compat.log')
    fh.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(fh)
    logger.setLevel(logging.INFO)



_HTTPD = None
_HTTPD_THREAD = None
_HTTPD_LOCK = Lock()
_MANIFESTS = {}
_LATEST = None





class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _get_manifest(self):
        path = self.path.split('?', 1)[0]
        if path == '/manifest.mpd':
            mid = _LATEST
        elif path.startswith('/manifest/') and path.endswith('.mpd'):
            mid = path[len('/manifest/'):-4]
        else:
            mid = None
        if not mid:
            return None
        return _MANIFESTS.get(mid)

    def _handle_proxy_head(self, target):
        logger.info('proxy HEAD -> %s', target)
        try:
            req = urllib.request.Request(target, method='HEAD')
            with urllib.request.urlopen(req, timeout=8) as r:
                headers = dict(r.getheaders())
                status = getattr(r, 'status', 200)
            return status, headers
        except urllib.error.HTTPError as e:
            logger.info('proxy HEAD HTTPError %s for %s', e.code, target)
            return e.code, dict(e.headers or {})
        except Exception as e:
            logger.exception('proxy HEAD failed %s', target)
            return None, {}

    def do_HEAD(self):
        path = self.path.split('?', 1)[0]
        if path == '/proxy':
            qs = parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '')
            target = qs.get('url', [None])[0]
            if target:
                target = unquote(target)
                status, headers = self._handle_proxy_head(target)
                if status is None:
                    self.send_response(502)
                    self.end_headers()
                    return
                self.send_response(status)
                for k in ('Content-Type', 'Content-Length', 'Accept-Ranges', 'ETag'):
                    if k in headers:
                        self.send_header(k, headers[k])
                self.end_headers()
                return
        payload = self._get_manifest()
        if payload is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path == '/proxy':
            qs = parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '')
            target = qs.get('url', [None])[0]
            if target:
                target = unquote(target)
                try:
                    logger.info('proxy GET -> %s (Range=%s)', target, self.headers.get('Range'))
                    req = urllib.request.Request(target, method='GET')
                    range_hdr = self.headers.get('Range')
                    if range_hdr:
                        req.add_header('Range', range_hdr)
                    with urllib.request.urlopen(req, timeout=15) as r:
                        status = getattr(r, 'status', 200)
                        resp_headers = dict(r.getheaders())
                        self.send_response(status)
                        for k, v in resp_headers.items():
                            if k.lower() in ('content-type', 'content-length', 'accept-ranges', 'etag', 'content-range'):
                                self.send_header(k, v)
                        self.end_headers()
                        try:
                            while True:
                                chunk = r.read(65536)
                                if not chunk:
                                    break
                                try:
                                    self.wfile.write(chunk)
                                except BrokenPipeError:
                                    logger.info('client closed connection during proxy GET')
                                    break
                        except Exception:
                            logger.exception('error while streaming proxy response')
                    return
                except urllib.error.HTTPError as e:
                    logger.info('proxy GET HTTPError %s for %s', e.code, target)
                    try:
                        self.send_response(e.code)
                        self.end_headers()
                    except Exception: pass
                    return
                except Exception:
                    logger.exception('proxy GET failed for %s', target)
                    try:
                        self.send_response(502)
                        self.end_headers()
                    except Exception: pass
                    return
        payload = self._get_manifest()
        if payload is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

def start_httpd(manifest):
    global _HTTPD, _HTTPD_THREAD, _LATEST
    mid = uuid4().hex
    with _HTTPD_LOCK:
        _MANIFESTS[mid] = manifest
        _LATEST = mid
        if _HTTPD is None:
            _HTTPD = HTTPServer(('127.0.0.1', 0), _Handler)
            _HTTPD_THREAD = Thread(target=_HTTPD.serve_forever)
            _HTTPD_THREAD.daemon = True
            _HTTPD_THREAD.start()
    return f"http://127.0.0.1:{_HTTPD.server_port}/manifest/{mid}.mpd"

def build_dash_manifest(duration, dash_video, dash_audio):
    mpd = f"<?xml version='1.0' encoding='utf-8'?><MPD mediaPresentationDuration='PT{int(duration)}S'></MPD>"
    return start_httpd(mpd.encode('utf-8'))

def build_dash_manifest_with_refresh(duration, dash_video, dash_audio, refresh_callback):
    return build_dash_manifest(duration, dash_video, dash_audio)

def is_dash_format(fmt):
    return fmt.get('container', '').endswith('_dash')

def select_dash_formats(formats, maxheight=1080):
    dash_video = [f for f in formats if f.get('vcodec') and f.get('container', '').endswith('_dash')]
    dash_audio = [f for f in formats if f.get('acodec') and f.get('container', '').endswith('_dash')]
    return dash_video, dash_audio
