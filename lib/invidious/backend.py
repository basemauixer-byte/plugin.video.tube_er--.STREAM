"""One selected server and its account identity; no network or Kodi imports at load."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
from urllib.parse import urlsplit, urlunsplit


def get_setting(key):
    import xbmcaddon
    settings = xbmcaddon.Addon('plugin.video.tube_er').getSettings()
    if key in ('auth.enabled', 'tubehaus.enabled', 'tubehaus.cast.shared'):
        return str(settings.getBool(key)).lower()
    return settings.getString(key)


def clean_url(value):
    parts = urlsplit(value.strip().rstrip('/'))
    if (parts.scheme not in ('http', 'https') or not parts.hostname or
            parts.username is not None or parts.password is not None or parts.query or parts.fragment):
        raise ValueError('Server URL must be HTTP(S), without credentials, query or fragment')
    parts.port  # Validate the port before any request can be made.
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip('/'), '', ''))


@dataclass(frozen=True)
class Backend:
    kind: str
    url: str
    api_path: str = 'api/v1'
    username: str = ''
    password: str = field(default='', repr=False)
    sid: str = field(default='', repr=False)
    auth_enabled: bool = False

    @property
    def namespace(self):
        identity = '\0'.join((self.kind, self.url, self.username, str(self.auth_enabled)))
        return self.kind + '-' + sha256(identity.encode()).hexdigest()[:20]

    @property
    def request_token(self):
        """Compare a queued operation's full profile without sending credentials."""
        identity = [self.kind, self.url, self.api_path, self.username, self.password,
                    self.sid, self.auth_enabled]
        return sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()

    @property
    def label(self):
        # TUBEHAUS :: Unified visible brand; backend identifiers remain compatible.
        # return 'ZMRD|HAUS (TUBEHAUS)' if self.kind == 'tubehaus' else 'INVIDIOUS'
        return 'ZMRD|HAUS' if self.kind == 'tubehaus' else 'INVIDIOUS'


DEFAULT_BACKEND = 'tubehaus'
TUBEHAUS_LAN_HOST = '192.168.200.100'
TUBEHAUS_LAN_URL = f'http://{TUBEHAUS_LAN_HOST}:58080'


def read_backend(get=None):
    get = get or get_setting
    kind = get('backend.type') or DEFAULT_BACKEND
    if kind not in ('invidious', 'tubehaus'):
        raise ValueError('Unknown backend')
    if kind == 'tubehaus':
        value = (get('tubehaus.url') or '').strip().rstrip('/')
        if value in (TUBEHAUS_LAN_HOST, f'http://{TUBEHAUS_LAN_HOST}', f'{TUBEHAUS_LAN_HOST}:58080'):
            value = TUBEHAUS_LAN_URL
        return Backend(kind, clean_url(value or 'https://yt.south-fork.uk'),
                       username=get('tubehaus.username'), password=get('tubehaus.password'), auth_enabled=True)
    return Backend(kind, clean_url(get('instance.uri') or 'http://192.168.200.100:53000'),
                   api_path=(get('instance.path') or 'api/v1').strip('/'),
                   username=get('auth.username'), password=get('auth.password'), sid=get('auth.sid'),
                   auth_enabled=get('auth.enabled').lower() == 'true')


def is_tubehaus():
    return read_backend().kind == 'tubehaus'


def liked_playlist_id():
    return 'likes' if is_tubehaus() else get_setting('liked_playlist_id')


def claim_legacy_profile(marker, namespace):
    """The first creator owns legacy data; competing profiles never overwrite it."""
    try:
        with marker.open('x', encoding='utf-8') as target:
            target.write(namespace)
    except FileExistsError:
        pass
    return marker.read_text(encoding='utf-8') == namespace



def scoped_public(func):
    """Refresh profile-bound service state even before Kodi delivers SettingsChanged."""
    from functools import wraps
    from iapc import public
    @public
    @wraps(func)
    def guarded(self, *args, **kwargs):
        if getattr(self, '_profile', None) != read_backend().namespace:
            self.__setup__()
        return func(self, *args, **kwargs)
    return guarded
