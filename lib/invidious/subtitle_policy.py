"""Shared switch for subtitle work initiated by this add-on."""


def subtitles_enabled():
    try:
        import xbmcaddon
        value = xbmcaddon.Addon('plugin.video.tube_er').getSetting('subtitles.enabled').lower()
        return value in ('', 'true')
    except Exception:
        return False
