# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module: folders.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################


from invidious.presentation import get_art

from nuttig import (
    localizedString
)





# ============================================================================== #
# Folders ---------------------------------------------------------------------- #


__folders__ = {

    "folders": {
    
        # --- PŘIDÁNA SLOŽKA PRO LIKED VIDEA

        "liked_playlist": {
            "title": localizedString(32001),
            "setting": "auth.enabled",
            "action": "liked_playlist",
            "art_id": "FAVOURITE"
        },

        "user_playlists": {
            "title": localizedString(32002),
            "setting": "auth.enabled",
            "action": "user_playlists",
            "art_id": "PLAYLIST"
        },
        "feed": {
            "title": localizedString(32003),
            "setting": "home.feed",
            "art_id": "CHANNEL"
        },
        "subscriptions": {
            "title": localizedString(32004),
            "setting": "auth.enabled",
            "action": "subscriptions",
            "art_id": "SUBS"
        },
        "popular": {
            "title": localizedString(32005),
            "setting": "home.popular",
            "art_id": "POPULAR"
        },

        "trending": {
            "title": localizedString(32006),
            "setting": "home.trending",
            "art_id": "TRENDY",
            "folders": {

                "music": {
                    "action": "trending",
                    "title": localizedString(32007),
                    "art_id": "MUSIC",
                    "properties": {"SpecialSort": "top"},
                    "kwargs": {
                        "type": "music",
                        "category": "HUDBA"
                    }
                },
                "gaming": {
                    "action": "trending",
                    "title": localizedString(32008),
                    "art_id": "GAMES",
                    "properties": {"SpecialSort": "top"},
                    "kwargs": {
                        "type": "gaming",
                        "category": localizedString(30320)
                    }
                },
                "movies": {
                    "action": "trending",
                    "title": localizedString(32009),
                    "art_id": "MOVIE",
                    "properties": {"SpecialSort": "top"},
                    "kwargs": {
                        "type": "movies",
                        "category": localizedString(30330)
                    }
                }
            }
        },

        "watch_history": {
            "title": localizedString(32010),
            "setting": "auth.enabled",
            "action": "watch_history",
            "art_id": "HISTORY"
        },
        "search": {
            "title": localizedString(32011),
            "art_id": "SEARCH"
        }
    }
}


# ============================================================================== #
# Folders ---------------------------------------------------------------------- #


class Folder(dict):

    def __init__(self, action, folder):

        art_id = folder.get("art_id", "TUBE")


        # base = "special://home/addons/plugin.video.tube_er/resources/icons/"
        # 
        # 
        # poster_id = "SEARCH" if art_id == "TUBE" else art_id
        # wide_id = "SEARCH" if art_id == "TUBE" else art_id
        # 
        # clearlogo_img = f"{base}CLEARLOGO--TUBE.webp" if art_id == "TUBE" else f"{base}CLEARLOGO--TUBE--{art_id}.webp"
        # 
        # art_dict = {
        #     "icon": f"{base}MAIN--{art_id}.webp",
        #     "thumb": f"{base}MAIN--{art_id}.webp",
        #     "poster": f"{base}POSTER--TUBE--{poster_id}.webp",
        #     "landscape": f"{base}WIDE--TUBE--{wide_id}.webp",
        #     "square": f"{base}MAIN--{art_id}.webp",
        #     "fanart": f"{base}FANART--DEVELOPMENT.webp",
        #     "clearlogo": clearlogo_img,
        #     "banner": f"{base}BANNER--TUBE.webp"
        # }

        art_dict = get_art(art_id)

        return super(Folder, self).__init__(
            title=folder["title"],
            action=folder.get("action", action),
            setting=folder.get("setting"),
            art=art_dict,
            properties=folder.get("properties"),
            kwargs=folder.get("kwargs", {})
        )


# ============================================================================== #
# Folders ---------------------------------------------------------------------- #


def getFolders(*paths):
    folders = __folders__["folders"]
    for path in paths:
        folders = folders.get(path, {}).get("folders", {})
    return [Folder(*item) for item in folders.items()]
