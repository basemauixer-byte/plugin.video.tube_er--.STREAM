# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module: utils.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import xbmcgui
from invidious.presentation import get_art
import xbmcvfs


from nuttig import (
    localizedString,
    yesnoDialog,
    ListItem,
    buildUrl
)





# ============================================================================== #
# ---  CENTRÁLNÍ NOTIFIKACE S VLASTNÍMI IKONAMI  ------------------------------- #



def show_notification(message, title="[COLOR orange]| TUBE.ER : EVENT |[/COLOR]", is_error=False, time=3000):

    """
    NOTIFY :: ICONS
    -- is_error=False  ->  Žlutá / Info ikona
    -- is_error=True   ->  Červená / Error ikona
    """

    base_path = "special://home/addons/plugin.video.tube_er/resources/icons/"


    # --- UPRAV SI NÁZVY SOUBORŮ PODLE TVÝCH SKUTEČNÝCH IKON

    icon_info = xbmcvfs.translatePath(f"{base_path}NOTIFY--INFO.webp")
    icon_error = xbmcvfs.translatePath(f"{base_path}NOTIFY--ERROR.webp")
    
    icon = icon_error if is_error else icon_info
    
    xbmcgui.Dialog().notification(title, message, icon, time)



# ============================================================================== #
# ---  Dynamická logika pro AF3 grafiku  --------------------------------------- #



# Original per-module artwork map (replaced by verified shared paths):
# def get_full_art(art_id):
#
#     if not art_id:
#         art_id = "TUBE"
#
#     base = "special://home/addons/plugin.video.tube_er/resources/icons/"
#
#     if art_id == "NEXT":
#         thumb = f"{base}ADDON--NEXT.webp"
#         return {
#             "icon": thumb, "thumb": thumb, "poster": thumb, "landscape": thumb, 
#             "square": thumb, "fanart": f"{base}FANART--DEVELOPMENT.webp",
#             "clearlogo": f"{base}CLEARLOGO--TUBE.webp", "banner": f"{base}BANNER--TUBE.webp"
#         }
#     elif art_id == "PREVIOUS":
#         thumb = f"{base}ADDON--BACK.webp"
#         return {
#             "icon": thumb, "thumb": thumb, "poster": thumb, "landscape": thumb, 
#             "square": thumb, "fanart": f"{base}FANART--DEVELOPMENT.webp",
#             "clearlogo": f"{base}CLEARLOGO--TUBE.webp", "banner": f"{base}BANNER--TUBE.webp"
#         }
#
#     poster_id = "SEARCH" if art_id == "TUBE" else art_id
#     wide_id = "SEARCH" if art_id == "TUBE" else art_id
#
#     # --- Ošetření přesně podle tvého stromu : CLEARLOGO--TUBE.webp vs CLEARLOGO--TUBE--***.webp
#
#     clearlogo_img = f"{base}CLEARLOGO--TUBE.webp" if art_id == "TUBE" else f"{base}CLEARLOGO--TUBE--{art_id}.webp"
#
#     return {
#         "icon": f"{base}MAIN--{art_id}.webp",
#         "thumb": f"{base}MAIN--{art_id}.webp",
#         "poster": f"{base}POSTER--TUBE--{poster_id}.webp",
#         "landscape": f"{base}WIDE--TUBE--{wide_id}.webp",
#         "square": f"{base}MAIN--{art_id}.webp",
#         "fanart": f"{base}FANART--DEVELOPMENT.webp",
#         "clearlogo": clearlogo_img,
#         "banner": f"{base}BANNER--TUBE.webp"
#     }

def get_full_art(art_id):
    return get_art(art_id)



# ============================================================================== #
# Misc useful items ------------------------------------------------------------ #



def __makeItem__(label, url, art_id="TUBE", isFolder=True, properties=None, **kwargs):

    if isinstance(label, int):
        text = localizedString(label)
        if "[COLOR" in text or "[B]" in text:
            title = text
        else:
            title = f"[B][COLOR orange]| {text} |[/COLOR][/B]"
    else:
        title = label

    full_art = get_full_art(art_id)

    li = ListItem(
        title,
        buildUrl(url, **kwargs),
        isFolder=isFolder,
        isPlayable=False,
        properties=properties,
        infoLabels={"video": {"title": title, "plot": title}},
        **full_art
    )

    try:
        info = li.getVideoInfoTag()

        # --- ZMĚNA : Vše nastavujeme jako video, aby Yatse netlačil Postery pro TVShows.

        info.setMediaType("video")
    except:
        pass

    try:
        li.setArt(full_art)
    except:
        pass

    return li


# ============================================================================== #
# --- Settings item


def settingsItem(url, **kwargs):
    return __makeItem__(
        localizedString(43110),
        url,
        art_id="SETTINGS",
        isFolder=False,
        properties={"SpecialSort": "bottom"},
        **kwargs
    )


# ============================================================================== #
# --- New Query item


def newQueryItem(url, **kwargs):
    return __makeItem__(
        30410,
        url,
        art_id="SEARCH",
        properties={"SpecialSort": "top"},
        **kwargs
    )


# ============================================================================== #
# --- Channels item


def channelsItem(url, **kwargs):
    return __makeItem__(
        30110,
        url,
        art_id="CHANNEL",
        properties={"SpecialSort": "top"},
        **kwargs
    )


# ============================================================================== #
# --- Navigation item


__navigation_targets__ = {
    "previous": (30001, "PREVIOUS", {"SpecialSort": "top", "tubeer.navigation": "true"}),
    "next": (30002, "NEXT", {"SpecialSort": "bottom", "tubeer.navigation": "true"})
}


def navigationItem(target, url, **kwargs):
    label, base_art_id, properties = __navigation_targets__[target]
    return __makeItem__(
        label,
        url,
        art_id=base_art_id,
        properties=properties,
        **kwargs
    )



# ============================================================================== #
# --- Dialogs ------------------------------------------------------------------ #



def confirm():
    return yesnoDialog(localizedString(90001))



# ============================================================================== #
# --- FIX ---------------------------------------------------------------------- #



def show_progress(*args, **kwargs):

    """
    PIERS :: PROGRESS
    -- Prázdná funkce pro ignorování ukazatele průběhu v Kodi 22
    """

    pass
