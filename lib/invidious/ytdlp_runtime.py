"""Private yt-dlp process and release management for TUBE.ER."""
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path
from urllib.request import urlopen

KODI_PATH = 'special://userdata/DATA--TUBE/RUNTIME/ytdlp/'
_REPOS = {'stable': 'yt-dlp', 'nightly': 'yt-dlp-nightly-builds'}
_MAX_RELEASE_SIZE = 16 * 1024 * 1024


class Unavailable(RuntimeError):
    """The selected runtime could not start."""


def _python():
    if Path('/.flatpak-info').is_file():
        return ['/usr/bin/flatpak-spawn', '--host', '/usr/bin/python3']
    python = shutil.which('python3')
    if not python:
        raise Unavailable('python3 unavailable')
    return [python]


def _request(source, operation, *, timeout=10, **payload):
    # Pass code by value so host Python does not need the sandbox's addon path.
    command = [*_python(), '-I', '-S', '-B', '-c', Path(__file__).read_text(),
               str(source), operation]
    try:
        proc = subprocess.run(command, input=json.dumps(payload), capture_output=True,
                              encoding='utf-8', timeout=timeout, check=False)
        if proc.returncode:
            raise Unavailable(f'worker exited with status {proc.returncode}')
        reply = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise Unavailable(type(exc).__name__) from exc
    if 'error' in reply:
        error = Unavailable if reply.get('startup') else RuntimeError
        raise error(reply['error'])
    return reply['result']


class _Downloader:
    def __init__(self, source, options):
        self.source = source
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def extract_info(self, url, *, download):
        return _request(self.source, 'extract', timeout=45, options=self.options, url=url, download=download)

    def download(self, urls):
        return _request(self.source, 'download', timeout=45, options=self.options, urls=urls)


class _Runtime:
    def __init__(self, source):
        self.source = source
        self.details = _request(source, 'probe')
        self.YoutubeDL = partial(_Downloader, source)


def _state(root):
    try:
        state = json.loads((root / '.tube-er-runtime.json').read_text())
    except FileNotFoundError:
        return {'current': '.', 'previous': None}
    except (OSError, ValueError) as exc:
        raise Unavailable('invalid runtime state') from exc
    if not isinstance(state, dict) or set(state) != {'current', 'previous'}:
        raise Unavailable('invalid runtime state')
    names = [state['current']]
    if state['previous'] is not None:
        names.append(state['previous'])
    if any(not isinstance(name, str) or not re.fullmatch(r'\.|yt-dlp-[0-9a-f]{64}\.zip', name)
           for name in names):
        raise Unavailable('invalid runtime path')
    return state


def load(root):
    root = Path(root).resolve()
    source = root / _state(root)['current']
    if not source.exists():
        raise Unavailable('runtime path missing')
    return _Runtime(source)


def _release(channel):
    repo = _REPOS[channel]
    url = f'https://api.github.com/repos/yt-dlp/{repo}/releases/latest'
    with urlopen(url, timeout=15) as response:
        release = json.load(response)
    tag = release['tag_name']
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+){2,3}', tag):
        raise ValueError('unexpected release tag')
    asset = next(item for item in release['assets'] if item['name'] == 'yt-dlp')
    digest = asset.get('digest') or ''
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError('release digest unavailable')
    with urlopen(f'https://github.com/yt-dlp/{repo}/releases/download/{tag}/yt-dlp', timeout=20) as response:
        payload = response.read(_MAX_RELEASE_SIZE + 1)
    if len(payload) > _MAX_RELEASE_SIZE:
        raise ValueError('release too large')
    return payload, digest.removeprefix('sha256:')


@contextlib.contextmanager
def _locked(root):
    import fcntl

    root.mkdir(parents=True, exist_ok=True)
    with (root / '.tube-er-runtime.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _publish(path, content, validate=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as output:
        staged = Path(output.name)
        try:
            with output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            if validate:
                validate(staged)
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def _activate(root, current, previous):
    state = json.dumps({'current': current, 'previous': previous})
    _publish(root / '.tube-er-runtime.json', state.encode())


def update(root, channel='nightly'):
    payload, digest = _release(channel)
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError('release checksum mismatch')
    root = Path(root).resolve()
    archive = root / f'yt-dlp-{digest}.zip'
    with _locked(root):
        active = _state(root)['current']
        if not archive.exists():
            _publish(archive, payload, _Runtime)
        runtime = _Runtime(archive)
        if active != archive.name:
            _activate(root, archive.name, active)
        return runtime.details


def rollback(root):
    root = Path(root).resolve()
    with _locked(root):
        state = _state(root)
        previous = state['previous']
        if previous is None:
            raise ValueError('no previous release')
        runtime = _Runtime(root / previous)
        _activate(root, previous, state['current'])
        return runtime.details


def _worker(source, operation):
    sys.path.insert(0, source)
    startup = True
    try:
        with contextlib.redirect_stdout(sys.stderr):
            import yt_dlp
            import yt_dlp_ejs
            from yt_dlp.version import __version__

            details = {'yt_dlp': [__version__, yt_dlp.__file__],
                       'ejs': [yt_dlp_ejs.version, yt_dlp_ejs.__file__]}
            if not all(Path(path).is_relative_to(source) for _, path in details.values()):
                raise ImportError('runtime package loaded outside its source')
            startup = False
            if operation == 'probe':
                result = details
            else:
                request = json.load(sys.stdin)
                options = dict(request['options'], plugin_dirs=[])
                with yt_dlp.YoutubeDL(options) as ydl:
                    if operation == 'extract':
                        info = ydl.extract_info(request['url'], download=request['download'])
                        result = ydl.sanitize_info(info) if info is not None else None
                    elif operation == 'download':
                        result = ydl.download(request['urls'])
                    else:
                        raise ValueError('unknown worker operation')
        print(json.dumps({'result': result}))
    except Exception as exc:  # noqa: BLE001 - process boundary
        # Never pass URLs, headers or cookies through Kodi's logs on errors.
        print(json.dumps({'error': type(exc).__name__, 'startup': startup}))


if __name__ == '__main__':
    _worker(*sys.argv[1:])
