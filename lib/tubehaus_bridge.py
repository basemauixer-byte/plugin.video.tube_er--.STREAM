# -*- coding: utf-8 -*-

import http.client
import ipaddress
import json
import re
import socket
import threading
import time
import uuid
import weakref

from http.cookies import SimpleCookie
from urllib.parse import urlencode, urlsplit



# --- TUBEHAUS :: Keep credentials out of repr/logging and separate from Invidious.



DEFAULT_DEVICE_NAME = '[ TUBE.ER ] :: HOSTNAME'


def format_device_name(name, hostname=None):
    template = name.strip()
    if not template or template == 'XBMC : HOSTNAME':
        template = DEFAULT_DEVICE_NAME
    if 'HOSTNAME' in template:
        short_host = (hostname or socket.gethostname()).split('.', 1)[0]
        template = template.replace('HOSTNAME', short_host)
    return template[:40]


class Config:
    def __init__(self, enabled, url, username, password, name, device_id, *, shared=False):
        self.enabled = enabled
        self.url = url.strip().rstrip('/')
        self.username = username.strip()
        self.password = password
        self.name = name
        self.device_id = device_id
        self.shared = shared


    def __repr__(self):
        return '<TUBEHAUS Config>'

    def key(self):
        return (self.enabled, self.url, self.username, self.password, self.name, self.device_id, self.shared)

    def device_name(self, hostname=None):
        return format_device_name(self.name, hostname)


    def validate(self):
        u = urlsplit(self.url)
        if u.scheme not in ('https', 'http') or not u.hostname or u.username or u.password:

            # --- TUBEHAUS :: Unified visible error branding.
            #     raise ValueError('Invalid TUBEHAUS URL')

            raise ValueError('Invalid ZMRD|HAUS URL')
        if u.query or u.fragment or any(c in self.url for c in '\r\n'):

            # --- TUBEHAUS :: Unified visible error branding.
            #     raise ValueError('Invalid TUBEHAUS URL')

            raise ValueError('Invalid ZMRD|HAUS URL')
        if u.scheme == 'http':
            try:
                local = ipaddress.ip_address(u.hostname).is_private
            except ValueError:
                local = u.hostname == 'localhost' or u.hostname.endswith('.local')
            if not local:
                raise ValueError('Use HTTPS outside the local network')
        if not re.fullmatch(r'[\w-]{8,64}', self.device_id):
            raise ValueError('Invalid device ID')
        if not self.username or not self.password:

            # --- TUBEHAUS :: Unified visible error branding.
            #     raise ValueError('TUBEHAUS account is required')

            raise ValueError('ZMRD|HAUS account is required')


# --- TUBEHAUS :: Only numeric status reaches logs, never bodies, cookies or URLs.


class BridgeError(Exception):
    def __init__(self, status=0):
        self.status = status
        super().__init__('TUBEHAUS request failed ({})'.format(status))


class Cancelled(Exception):
    pass


def retry_delay(failures, status=0):
    if status == 429:
        return 600
    if status in (401, 403):
        return 60
    return min(30, 2 ** min(max(failures, 1), 5))


# --- TUBEHAUS :: Memory-only cookies, no redirects, bounded body and cancellable socket.


class Transport:
    def __init__(self):
        self.lock = threading.Lock()
        self.connection = None
        self.active_socket = None
        self.cookies = {}
        self.url = ''

    def configure(self, url):
        self.url = url

    def reset(self):
        self.cookies.clear()

    def cancel(self):
        with self.lock:
            conn = self.connection
            if conn is not None:
                try:
                    active_socket = self.active_socket or conn.sock
                    if active_socket:
                        active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()

    def request(self, method, path, *, query=None, body=None, cancel=None):
        if cancel and cancel.is_set():
            raise Cancelled()
        u = urlsplit(self.url)
        cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
        conn = cls(u.hostname, u.port, timeout=3)
        with self.lock:
            self.connection = conn
        try:
            conn.connect()
            if cancel and cancel.is_set():
                raise Cancelled()
            with self.lock:
                self.active_socket = conn.sock
            conn.sock.settimeout(30)
            target = u.path.rstrip('/') + path
            if query:
                target += '?' + urlencode(query)
            headers = {'Accept': 'application/json', 'Cache-Control': 'no-store',
                       'User-Agent': 'TUBE.ER-TUBEHAUS/1'}

            # --- TUBEHAUS :: Match same-origin browser requests; reverse proxy checks Origin.

            headers['Origin'] = '{}://{}'.format(u.scheme, u.netloc)
            if self.cookies:
                headers['Cookie'] = '; '.join(k + '=' + v for k, v in self.cookies.items())
            payload = None
            if body is not None:
                headers['Content-Type'] = 'application/json'
                payload = json.dumps(body).encode('utf-8')
            conn.request(method, target, body=payload, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise BridgeError(response.status)
            if 'application/json' not in (response.getheader('Content-Type') or ''):
                raise BridgeError()
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise BridgeError()
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise BridgeError()
            for key, value in response.getheaders():
                if key.lower() == 'set-cookie':
                    cookie = SimpleCookie()
                    cookie.load(value)
                    if u.scheme != 'https' and any(morsel['secure'] for morsel in cookie.values()):
                        self.cookies.clear()
                        raise BridgeError(401)
                    self.cookies.update({k: v.value for k, v in cookie.items()})
            if cancel and cancel.is_set():
                raise Cancelled()
            return result
        finally:
            with self.lock:
                if self.connection is conn:
                    self.connection = None
                    self.active_socket = None
                conn.close()


# --- TUBEHAUS :: Receiver runs outside IAPC; settings/shutdown interrupt in-flight wait.


class Receiver:
    def __init__(self, read_settings, transport, adapter, logger):
        self.read_settings, self.transport = read_settings, transport
        self.adapter, self.logger = adapter, logger
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.since = -1
        self.authenticated = False
        self.current = None
        self.thread = None
        self.report_thread = None
        self.report_transport = Transport()
        self.report_lock = threading.Lock()
        self.report_wake = threading.Event()
        self.report_session = None

    def set_report_session(self, session=None):
        with self.report_lock:
            if session is not None and (self.wake.is_set() or self.stopped.is_set()):
                return
            if self.report_session == session:
                return
            self.report_session = session
            self.report_wake.set()
            self.report_transport.cancel()

    def changed(self):
        self.wake.set()
        self.set_report_session()
        self.report_wake.set()
        self.adapter.deactivate()
        self.transport.cancel()

    def stop(self):
        self.stopped.set()
        self.changed()
        for thread in (self.thread, self.report_thread):
            if thread and thread is not threading.current_thread():
                thread.join(4)

    def start(self):
        self.thread = threading.Thread(target=self.run, name='TUBEHAUS-receiver', daemon=True)
        self.report_thread = threading.Thread(target=self.report, name='TUBEHAUS-state', daemon=True)
        self.report_thread.start()
        self.thread.start()
        return self

    def report(self):
        session, last = None, None
        while not self.stopped.is_set():
            self.report_wake.clear()
            with self.report_lock:
                current = self.report_session
            if current is None:
                session, last = None, None
                self.report_transport.reset()
                if not self.stopped.is_set():
                    self.report_wake.wait()
                continue
            if current != session:
                session, last = current, None
                url, device_id, cookies = session
                self.report_transport.configure(url)
                self.report_transport.cookies = dict(cookies)
            interval = 2
            try:
                state = self.adapter.playback_state()
                if state != last or state.get('playing'):
                    self.report_transport.request('POST', '/api/p/yt/cast/state',
                        body={'id': device_id, **state}, cancel=self.report_wake)
                    last = state
            except Cancelled:
                continue
            except BridgeError as error:
                interval = retry_delay(3, error.status) if error.status != 404 else 60
            except (OSError, ValueError, RuntimeError, http.client.HTTPException):
                interval = 8
            self.report_wake.wait(interval)
        self.report_transport.reset()

    def poll(self, config):
        if not config.enabled or self.stopped.is_set():
            return
        config.validate()
        if self.current != config.key():
            self.set_report_session()
            self.current = config.key()
            self.share_warning = False
            self.since, self.authenticated = -1, False
            self.transport.reset()
            self.transport.configure(config.url)
        self.adapter.activate()
        try:
            if not self.authenticated:
                result = self.transport.request('POST', '/api/p/auth/login',
                    body={'username': config.username, 'password': config.password}, cancel=self.wake)
                if not result.get('ok'):
                    raise BridgeError(401)
                self.authenticated = True
            query = {'id': config.device_id, 'since': self.since,
                     'name': config.device_name(), 'tv': '1'}
            if config.shared:
                if self.since < 0:
                    # Clear any private status before the same ID becomes visible to other accounts.
                    try:
                        self.transport.request('POST', '/api/p/yt/cast/state',
                                               body={'id': config.device_id}, cancel=self.wake)
                    except BridgeError as error:
                        if error.status != 404:
                            raise
                query.update(shared='1', remote_owned='1')
            else:
                query['remote'] = '1'
            data = self.transport.request('GET', '/api/p/yt/cast/wait',
                                          query=query, cancel=self.wake)
            if self.wake.is_set() or self.stopped.is_set():
                return
            if self.read_settings().key() != config.key():
                self.adapter.deactivate()
                return
            seq = data.get('seq')
            commands = data.get('cmds')
            if type(seq) is not int or seq < 0 or not isinstance(commands, list):
                raise BridgeError()
            if config.shared and data.get('shared') is not True and not self.share_warning:
                self.logger.warning('TUBEHAUS :: Server did not enable casting from all accounts')
                self.share_warning = True
            can_report = not config.shared or data.get('remote_owned') is True
            if can_report:
                self.set_report_session((config.url, config.device_id, self.transport.cookies.copy()))
            else:
                self.set_report_session()
            if seq < self.since:
                self.since = -1
                return
            self.since = seq
            for item in commands:
                if self.wake.is_set() or self.stopped.is_set():
                    return
                if isinstance(item, dict) and isinstance(item.get('cmd'), dict):
                    try:
                        self.adapter.command(item['cmd'])
                    except Exception:
                        self.logger.warning('TUBEHAUS :: Kodi command failed')
        except BridgeError as error:
            if error.status in (401, 403):
                self.authenticated, self.since = False, -1
                self.set_report_session()
                self.transport.reset()
            raise

    def run(self):
        failures = 0
        while not self.stopped.is_set():
            self.wake.clear()
            try:
                config = self.read_settings()
                if not config.enabled:
                    self.set_report_session()
                    self.adapter.deactivate()
                    self.since, self.authenticated, self.current = -1, False, None
                    self.transport.reset()
                    self.wake.wait(1)
                    continue
                self.poll(config)
                failures = 0
            except Cancelled:
                continue
            except Exception as error:
                if self.wake.is_set() or self.stopped.is_set():
                    continue
                failures += 1
                status = getattr(error, 'status', 0)
                if failures == 1:
                    self.logger.warning('TUBEHAUS :: Receiver unavailable (status {})'.format(status))
                self.wake.wait(60 if isinstance(error, ValueError) else retry_delay(failures, status))
        self.transport.reset()


# --- TUBEHAUS :: Dispatch exclusively to existing plugin; no extraction/resolver changes.


class KodiAdapter:
    def __init__(self, xbmc, player):
        self.xbmc, self.player = xbmc, player
        self.lock = threading.RLock()
        self.pending = None
        self.owned_file = None
        self.video_id = None
        self.owned_token = None
        self.queue_token = None
        self.enabled = True
        self.paused = False
        self.last_state = {}
        self.ended_state = {}

    def activate(self):
        with self.lock:
            self.enabled = True

    def deactivate(self):
        with self.lock:
            self.enabled = False
            self.pending = self.owned_file = self.video_id = self.owned_token = self.queue_token = None
            self.paused = False
            self.last_state = self.ended_state = {}

    def rpc(self, method, params):
        result = self.xbmc.executeJSONRPC(json.dumps(
            {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}))
        response = json.loads(result)
        if 'error' in response:
            raise BridgeError()
        return response.get('result')

    def set_playing(self, playing):
        kind = 'video' if self.player.isPlayingVideo() else 'audio'
        for active in self.rpc('Player.GetActivePlayers', {}) or []:
            if active.get('type') == kind and self.owns():
                self.rpc('Player.PlayPause', {'playerid': active['playerid'], 'play': playing})
                break

    def owns(self):
        try:
            return bool(self.owned_file and self.player.isPlayingVideo()
                        and self.player.getPlayingFile() == self.owned_file
                        and self.player.getVideoInfoTag().getUniqueID("tubehaus") == self.owned_token)
        except RuntimeError:
            # Playback can change between the native player calls.
            return False

    def av_started(self):
        with self.lock:
            if not self.enabled:
                return
            self.paused = False
            self.last_state = self.ended_state = {}
            if not self.player.isPlayingVideo():
                # CONNECT/PAPlayer is not a video-cast session.
                self.owned_file = self.owned_token = self.video_id = None
                if not self.pending:
                    self.queue_token = None
                return
            if not self.pending:
                tag = self.player.getVideoInfoTag()
                if self.queue_token and tag.getUniqueID('tubehaus') == self.queue_token:
                    self.owned_token = self.queue_token
                    self.owned_file = self.player.getPlayingFile()
                    self.video_id = tag.getUniqueID('tubeer.video')
                else:
                    self.owned_file = self.owned_token = self.video_id = self.queue_token = None
                return
            video, offset, deadline, token, playing = self.pending
            if time.monotonic() > deadline:
                self.pending = None
                return
            # TUBEHAUS :: Ignore manual playback and callbacks from superseded requests.
            if self.player.getVideoInfoTag().getUniqueID("tubehaus") != token:
                self.owned_file = self.owned_token = None
                return
            self.pending = None
            self.owned_file = self.player.getPlayingFile()
            self.owned_token = token
            self.video_id = video
            if offset:
                self.player.seekTime(offset)
            if not playing:
                self.set_playing(False)
                self.paused = True

    def set_paused(self, paused):
        with self.lock:
            self.paused = paused

    def playback_state(self):
        with self.lock:
            if not self.enabled:
                return {}
            if not self.owns() or not re.fullmatch(r'[\w-]{11}', self.video_id or ''):
                return self.ended_state
            self.last_state = {
                'v': self.video_id, 'pos': int(self.player.getTime() * 1000),
                'len': int(self.player.getTotalTime() * 1000), 'playing': not self.paused,
                'ended': False, 'title': self.player.getVideoInfoTag().getTitle()[:200],
            }
            return self.last_state

    def ended(self, natural=False):
        with self.lock:
            if natural and self.video_id and self.last_state.get('v') == self.video_id:
                self.ended_state = {**self.last_state, 'playing': False, 'ended': True,
                                    'pos': self.last_state['len'] or self.last_state['pos']}
            elif natural and re.fullmatch(r'[\w-]{11}', self.video_id or ''):
                self.ended_state = {'v': self.video_id, 'playing': False, 'ended': True}
            else:
                self.ended_state = {}
            self.last_state = {}
            self.owned_file = self.video_id = self.owned_token = None

    @staticmethod
    def seek_destination(cmd, position):
        if cmd.get('to') is not None:
            return max(0, min(86400, int(cmd['to'])))
        delta = max(-3600, min(3600, int(cmd.get('d') or 0)))
        return max(0, position + delta)

    def command(self, cmd):
        with self.lock:
            if not self.enabled:
                return
            typ = cmd.get('type')
            if typ == 'play':
                video = str(cmd.get('id', ''))
                if not re.fullmatch(r'[\w-]{11}', video):
                    return
                offset = max(0, min(86400, int(cmd.get('t') or 0)))
                playlist = str(cmd.get('list') or '')
                if playlist and not re.fullmatch(r'[\w-]{2,64}', playlist):
                    return
                if not playlist and self.owns() and self.video_id == video:
                    self.player.seekTime(offset)
                    self.set_playing(True)
                    return
                token = uuid.uuid4().hex
                self.last_state = self.ended_state = {}
                self.pending = (video, offset, time.monotonic() + 90, token, True)
                self.queue_token = token if playlist else None
                params = {'action': 'cast_play' if playlist else 'play', 'videoId': video, 'tubehaus_request': token}
                if playlist:
                    params['playlistId'] = playlist
                self.owned_file = self.video_id = None
                try:
                    uri = 'plugin://plugin.video.tube_er/?' + urlencode(params)
                    if playlist:
                        self.xbmc.executebuiltin('RunPlugin(' + uri + ')')
                    else:
                        self.rpc('Player.Open', {'item': {'file': uri}})
                except Exception:
                    self.pending = None
                    raise
            elif self.owns():
                if typ == 'toggle':
                    self.player.pause()
                elif typ == 'seek':
                    position = 0 if cmd.get('to') is not None else self.player.getTime()
                    self.player.seekTime(self.seek_destination(cmd, position))
                elif typ in ('pause', 'resume', 'stop'):
                    # The web receiver also interprets stop as pause.
                    self.set_playing(typ == 'resume')
            elif self.pending:
                video, offset, deadline, token, playing = self.pending
                if time.monotonic() > deadline:
                    self.pending = None
                    return
                if typ == 'seek':
                    offset = self.seek_destination(cmd, offset)
                elif typ in ('pause', 'resume', 'stop', 'toggle'):
                    playing = not playing if typ == 'toggle' else typ == 'resume'
                self.pending = (video, offset, deadline, token, playing)


# --- TUBEHAUS :: Add a non-default identity without replacing existing IDs or media settings.


def mark_item(item, token, video_id=None):
    if isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token):
        try:
            item.getVideoInfoTag().setUniqueID(token, 'tubehaus')
            if video_id:
                item.getVideoInfoTag().setUniqueID(video_id, 'tubeer.video')
        except Exception:

            # --- TUBEHAUS :: Missing marker disables remote ownership, never breaks playback.

            return False
        return True
    return False


# --- TUBEHAUS :: Lazy Kodi imports keep protocol tests independent of Kodi installation.


def receiver_config(device_id):
    from invidious.backend import read_backend, get_setting
    backend = read_backend()
    enabled = backend.kind == 'tubehaus' and get_setting('tubehaus.enabled') == 'true'
    return Config(enabled, backend.url if backend.kind == 'tubehaus' else '',
                  backend.username if enabled else '', backend.password if enabled else '',
                  get_setting('tubehaus.name'), device_id,
                  shared=enabled and get_setting('tubehaus.cast.shared') == 'true')


def start_bridge(logger):
    import xbmc
    import xbmcaddon
    addon = xbmcaddon.Addon('plugin.video.tube_er')
    device_id = addon.getSetting('tubehaus.device_id')
    if not re.fullmatch(r'[\w-]{8,64}', device_id or ''):
        device_id = uuid.uuid4().hex
        addon.setSetting('tubehaus.device_id', device_id)

    def settings():
        return receiver_config(device_id)

    class Player(xbmc.Player):
        def onAVStarted(self):
            try:
                if (adapter := adapter_ref()) is not None:
                    adapter.av_started()
            except Exception:
                logger.warning('TUBEHAUS :: Player callback failed')

        def onPlayBackStopped(self):
            if (adapter := adapter_ref()) is not None:
                adapter.ended()

        def onPlayBackEnded(self):
            if (adapter := adapter_ref()) is not None:
                adapter.ended(natural=True)

        def onPlayBackPaused(self):
            if (adapter := adapter_ref()) is not None:
                adapter.set_paused(True)

        def onPlayBackResumed(self):
            if (adapter := adapter_ref()) is not None:
                adapter.set_paused(False)

        def onPlayBackError(self):
            if (adapter := adapter_ref()) is not None:
                adapter.deactivate()

    # ---  Native callbacks can outlive their owner; never close a Player/adapter cycle.

    adapter_ref = lambda: None
    player = Player()
    adapter = KodiAdapter(xbmc, player)
    adapter_ref = weakref.ref(adapter)
    return Receiver(settings, Transport(), adapter, logger).start()
