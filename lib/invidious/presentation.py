"""Shared AF3 artwork and channel metadata. Never probes remote images."""
from functools import lru_cache
import os

import xbmc
import xbmcaddon
import xbmcvfs

from .artwork import image_quality
from . import render_context


@lru_cache(maxsize=128)
def _local_art(filename):
    root = xbmcvfs.translatePath(xbmcaddon.Addon('plugin.video.tube_er').getAddonInfo('path'))
    path = os.path.join(root, 'resources', 'icons', filename)
    return path if os.path.isfile(path) else ''


def _custom_image(value):
    if not value:
        return ''
    # Leave Kodi VFS/remote URLs alone; inspecting them could cause network I/O.
    if '://' in value and not value.startswith('special://'):
        return value
    def resolve():
        path = xbmcvfs.translatePath(value) if value.startswith('special://') else value
        return path if os.path.isfile(path) else ''
    # Custom files can appear/disappear while Kodi keeps the interpreter alive.
    return render_context.value(('presentation', 'custom_image', value), resolve)


def art_options():
    """Read one presentation snapshot; callers can share it within a directory."""
    addon = xbmcaddon.Addon('plugin.video.tube_er')
    return (image_quality(addon=addon), addon.getSetting('interface.poster_style') or 'portrait',
            addon.getSetting('interface.art_background') or 'video')


def get_art(art_id, fallback_thumb=None, fallback_fanart=None, *, options=None):
    if options is None:
        # art_options itself stays fresh for the final directory output policy.
        options = render_context.value(('presentation', 'art'), art_options)
    quality, poster_style, background = options
    fallback_thumb = _custom_image(fallback_thumb)
    fallback_fanart = _custom_image(fallback_fanart)
    if quality == 'local':
        # Also covers already cached metadata with a remote/proxy URL.
        if '://' in fallback_thumb:
            fallback_thumb = ''
        if '://' in fallback_fanart:
            fallback_fanart = ''
    art_id = art_id or 'TUBE'
    category = 'SEARCH' if art_id == 'TUBE' else art_id
    generic = _local_art('MAIN--TUBE.webp')
    nav = {'NEXT': 'ADDON--NEXT.webp', 'PREVIOUS': 'ADDON--BACK.webp'}.get(art_id)
    thumb = fallback_thumb or _local_art(nav or f'MAIN--{art_id}.webp') or generic
    content_wide = fallback_thumb if art_id != 'CHANNEL' else ''
    fanart = fallback_fanart or content_wide or _local_art('FANART--DEVELOPMENT.webp') or thumb
    local_poster = (_local_art('POSTER--TUBE.png') if art_id == 'TUBE' else
                    _local_art(f'POSTER--TUBE--{category}.webp') if not nav else '')
    poster = ((fallback_thumb or local_poster) if poster_style == 'thumbnail' and art_id in ('TUBE', 'PLAYLIST') else
              (local_poster or ('' if nav else _local_art('POSTER--TUBE.png')))) or thumb
    landscape = fallback_fanart or content_wide or (
        _local_art(f'WIDE--TUBE--{category}.webp') if not nav else '') or thumb
    logo = (_local_art(f'CLEARLOGO--TUBE--{art_id}.webp') if art_id != 'TUBE' else '') or _local_art('CLEARLOGO--TUBE.webp')
    banner = _local_art('BANNER--TUBE.webp') or _local_art('BANNER---TUBE.webp')
    square = (fallback_thumb if art_id == 'CHANNEL' else '') or _local_art(nav or f'MAIN--{art_id}.webp') or generic
    if background == 'brand':
        fanart = _local_art('FANART--DEVELOPMENT.webp') or thumb
    elif background == 'none':
        fanart = ''
    return {key: value for key, value in {
        'icon': thumb, 'thumb': thumb, 'square': square, 'poster': poster,
        'landscape': landscape, 'fanart': fanart, 'clearlogo': logo, 'banner': banner
    }.items() if value or key == 'fanart'}


def get_video_art(artwork, *, options=None):
    if options is None:
        options = render_context.value(('presentation', 'art'), art_options)
    quality, _, background = options
    artwork = artwork if quality != 'local' else {}
    art = get_art('TUBE', artwork.get('thumb'), options=options)
    brand = _local_art('FANART--DEVELOPMENT.webp')
    art['landscape'] = _custom_image(artwork.get('landscape')) or brand or art.get('thumb', '')
    if background not in ('none', 'brand'):
        art['fanart'] = _custom_image(artwork.get('fanart')) or brand
    return art


def _af3_landscape_enabled():
    return (xbmc.getSkinDir() == 'skin.arctic.fuse.3'
            and not xbmc.getCondVisibility('Skin.HasSetting(DisableLandscapeArt)'))


def set_video_art(item, artwork):
    art = get_video_art(artwork)
    item.setArt(art)
    if render_context.value(('presentation', 'af3_landscape'), _af3_landscape_enabled):
        item.setProperty('override_landscape', art.get('landscape', ''))
    for key in ('fanart_image', 'extrafanart_1'):
        item.setProperty(key, art.get('fanart', ''))


def apply_channel_metadata(info, channel):
    if not channel:
        return
    info.setDirectors([channel])
    # A channel is not a film studio. Opt-in preserves the old AF3 logo mapping.
    addon = render_context.value(('presentation', 'addon'),
                                 lambda: xbmcaddon.Addon('plugin.video.tube_er'))
    studio = render_context.value(('presentation', 'studio'),
                                  lambda: addon.getSetting('interface.channel_as_studio'))
    info.setStudios([channel] if studio.lower() == 'true' else [])
    role = render_context.value(('presentation', 'role'), lambda: addon.getLocalizedString(32019))
    info.setCast([xbmc.Actor(channel, role)])
