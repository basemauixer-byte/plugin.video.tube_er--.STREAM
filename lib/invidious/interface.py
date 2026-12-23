"""Read-only menu profiles. They never disable the underlying addon routes."""
PROFILES = {'custom', 'full', 'minimal', 'widgets', 'music'}


def _enabled(getter, key, default=False):
    value = getter(key)
    return str(value).lower() == 'true' if value not in (None, '') else default


def home_options(getter):
    profile = getter('interface.profile') or 'custom'
    if profile not in PROFILES:
        profile = 'custom'
    return {
        'profile': profile,
        'radio': profile in {'full', 'music'} or
                 (profile == 'custom' and _enabled(getter, 'home.radio', True)),
        'settings': profile != 'custom' or _enabled(getter, 'home.settings', True),
        'music': profile == 'music'
    }


def filter_folders(folders, getter, root=True):
    profile = home_options(getter)['profile'] if root else 'custom'
    allowed = {'minimal': {'liked_playlist', 'user_playlists', 'watch_history', 'search'},
               'music': {'search'}, 'widgets': set()}.get(profile)
    result = []
    for folder in folders:
        if allowed is not None and folder.get('action') not in allowed:
            continue
        setting = folder.get('setting')
        # Presets can expose optional home sections, never authenticated content.
        if setting and not (profile == 'full' and setting.startswith('home.')):
            if not _enabled(getter, setting, setting.startswith('home.')):
                continue
        result.append(folder)
    return result
