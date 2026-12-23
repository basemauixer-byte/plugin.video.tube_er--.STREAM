"""One private, read-only local shortcut for track pages. IAPC remains the fallback."""

import json
import os
import re
import socket
import stat

import xbmcgui

from .connect_pages import DEFAULT_PAGE_SIZE, PAGE_SIZES

KEY = 'tubeer.connect.page'
MAX_PAGE = 512 * 1024


def read_page(identifier, index, alternate, backend, size=DEFAULT_PAGE_SIZE):
    endpoint = xbmcgui.Window(10000).getProperty(KEY)
    if not isinstance(endpoint, str) or not endpoint or not hasattr(socket, 'AF_UNIX'):
        return None
    try:
        parent = os.stat(os.path.dirname(endpoint), follow_symlinks=False)
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            return None
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(0.35)
            conn.connect(endpoint)
            request = [backend.namespace, identifier, index, alternate]
            if size != DEFAULT_PAGE_SIZE:
                request.append(size)
            conn.sendall(json.dumps(request).encode() + b'\n')
            conn.settimeout(20)
            with conn.makefile('rb') as stream:
                raw = stream.read(MAX_PAGE + 1)
        if raw and len(raw) <= MAX_PAGE:
            response = json.loads(raw)
            if isinstance(response, dict) and 'videos' in response:
                return response
    except (OSError, ValueError):
        return None
    return None


def account_page(instance, backend, name, start, alternate, size=DEFAULT_PAGE_SIZE):
    # Return only one page, even when TubeHaus returns the entire account library.
    if name in ('@library', '@mine'):
        from .connect_feed import library_page
        return library_page(instance, backend.request_token, name[1:], start)
    from .connect_ui import tracks

    if name in ('@opened', '@searches', '@recommended'):
        from .connect_feed import cards

        entries = cards(instance, backend.request_token, name[1:])
        return {'videoCount': len(entries), 'videos': entries}
    seed = ''
    if name == '@quick':
        from .connect_feed import quick_picks

        seed, songs = quick_picks(instance, backend.request_token)
    else:
        state = instance.serverMusic('state', expected_profile=backend.request_token) or {}
        songs = state.get(name[1:]) or []
    visible = tracks(songs[start : start + size])
    if backend != instance.backend:
        return None
    session = instance.audio_session
    if name in ('@likes', '@recent'):
        session.restore_titles(instance, backend, visible)
    if backend != instance.backend or session is not instance.audio_session:
        return None
    session.remember(visible)
    urls = instance.connectURLs(
        [song['id'] for song in visible], start, False, alternate, expected_profile=backend.request_token
    )
    return {'seed': seed, 'videoCount': len(songs), 'videos': visible, '_connect_urls': urls}


def start_pages(instance, window):
    """No TCP listener, arbitrary RPC, account secrets or media on disk."""
    if not hasattr(socket, 'AF_UNIX'):
        return lambda: None
    import socketserver
    from uuid import uuid4
    from .data_paths import data_path
    from threading import Thread

    class Page(socketserver.StreamRequestHandler):
        timeout = 2

        def handle(self):
            try:
                args = json.loads(self.rfile.readline(512))
                if not isinstance(args, list) or len(args) not in (4, 5):
                    return
                profile, identifier, index, alternate = args[:4]
                size = args[4] if len(args) == 5 else DEFAULT_PAGE_SIZE
                if type(size) is not int or size not in PAGE_SIZES:
                    return
                backend = instance.backend
                if (
                    backend.namespace != profile
                    or backend.kind != 'tubehaus'
                    or not isinstance(identifier, str)
                    or (
                        identifier not in ('@library', '@mine', '@likes', '@recent', '@opened', '@searches', '@recommended', '@quick')
                        and not re.fullmatch(r'[A-Za-z0-9_-]{2,100}', identifier)
                    )
                    or type(index) is not int
                    or not 0 <= index <= (99000 if identifier == '@likes' else 9999)
                    or type(alternate) is not bool
                ):
                    return
                if identifier.startswith('@'):
                    page = account_page(instance, backend, identifier, index, alternate, size)
                else:
                    page = instance.connectPlaylist(
                        identifier,
                        index,
                        size,
                        browse_page=True,
                        alternate=alternate,
                        expected_profile=backend.request_token,
                    )
                if not page or backend != instance.backend:
                    return
                data = {key: page.get(key) for key in ('title', 'videoCount', 'videos', '_connect_urls', 'seed')}
                payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
                if len(payload) <= MAX_PAGE:
                    self.wfile.write(payload)
            except Exception:  # noqa: BLE001 - malformed requests and failures fall back to IAPC
                return

    directory = data_path('CONNECT', uuid4().hex[:16].upper())
    endpoint = str(directory / 'PAGES.SOCK')
    if len(os.fsencode(endpoint)) > 103:
        return lambda: None

    def cleanup():
        try:
            os.unlink(endpoint)
        except FileNotFoundError:
            pass
        directory.rmdir()

    try:
        directory.mkdir(mode=0o700, parents=True)
    except OSError:
        return lambda: None
    try:
        server = socketserver.UnixStreamServer(endpoint, Page)
        worker = Thread(target=server.serve_forever, args=(0.2,), name='TUBEER-pages', daemon=True)
        worker.start()
    except (OSError, RuntimeError):
        cleanup()
        return lambda: None
    window.setProperty(KEY, endpoint)

    def close():
        if window.getProperty(KEY) == endpoint:
            window.clearProperty(KEY)
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
        cleanup()

    return close
