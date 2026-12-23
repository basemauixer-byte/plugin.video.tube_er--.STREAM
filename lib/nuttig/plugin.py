# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module:  plugin.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################





__all__ = ["action", "Plugin"]





import xbmcplugin


from functools import (
    wraps
)

from .execute import (
    executeBuiltin
)

from .objects import (
    List
)

from .addon import (
    maybeLocalize,
    Logger
)





__invalid_action__ = "Invalid action '{}'"





# action -----------------------------------------------------------------------



def action(
    action=None,
    category=None,
    content=None,
    directory=True,
    updateListing=False,
    cacheToDisc=True,
    view=0
):
    def decorator(func):
        func.__action__ = True
        @wraps(func)
        def wrapper(self, **kwargs):
            success = False
            try:
                self.__action__ = action or func.__name__
                self.__category__ = maybeLocalize(category)
                self.__content__ = content
                self.__updateListing__ = updateListing
                self.__cacheToDisc__ = cacheToDisc

                success = func(self, **kwargs)

                # OPRAVA: Pokud funkce kvůli chybě yt-dlp vrátí None, změníme to na False
                if success is None:
                    success = False

            except Exception as error:
                success = False
                raise error
            finally:
                if directory:
                    self.endDirectory(
                        success,
                        updateListing=self.__updateListing__,
                        cacheToDisc=self.__cacheToDisc__
                    )
                if view:
                    executeBuiltin("Container.SetViewMode", f"{view}")
                self.__cacheToDisc__ = True
                self.__updateListing__ = False
                self.__content__ = None
                self.__category__ = None
                self.__action__ = None
        return wrapper
    return decorator




# ------------------------------------------------------------------------------
# Plugin



class Plugin(object):

    def __init__(self, url, handle):
        self.logger = Logger(component="plugin")
        self.url = url
        self.__handle__ = handle
        self.__action__ = None
        self.__category__ = None
        self.__content__ = None



    # dispatch -----------------------------------------------------------------



    def dispatch(self, **kwargs):
        try:
            action = getattr(self, (name := kwargs.pop("action", "home")))
        except AttributeError:
            raise AttributeError(__invalid_action__.format(name)) from None
        if not callable(action) or not getattr(action, "__action__", False):
            raise Exception(__invalid_action__.format(name))
        return action(**kwargs)



    # utils --------------------------------------------------------------------



    def addItem(self, item):
        if (
            item and
            not xbmcplugin.addDirectoryItem(self.__handle__, *item.asItem())
        ):
            raise
        return True


    def addItems(self, items, *args, **kwargs):
        if isinstance(items, List):
            items = items.getItems(self.url, *args, **kwargs)
        if (
            not xbmcplugin.addDirectoryItems(
                self.__handle__, [item.asItem() for item in items if item]
            )
        ):
            raise
        return True


    def addDirectory(self, items, *args, **kwargs):
        if isinstance(items, List):
            if (category := items.category):
                self.__category__ = (
                    f"{self.__category__} / {maybeLocalize(category)}"
                    if self.__category__ else maybeLocalize(category)
                )
            if (content := items.content):
                self.__content__ = content
        return self.addItems(items, *args, **kwargs)


    def endDirectory(self, success, updateListing=False, cacheToDisc=True):

        # OPRAVA: Převedení hodnoty success na striktní boolean (True/False)
        # Tím se zabrání "TypeError: 'NoneType' object cannot be interpreted as an integer" v Kodi jádře

        success = bool(success)

        if success:
            if self.__content__:
                xbmcplugin.setContent(self.__handle__, self.__content__)
            if self.__category__:
                xbmcplugin.setPluginCategory(self.__handle__, self.__category__)
        xbmcplugin.endOfDirectory(
            self.__handle__, success, updateListing, cacheToDisc
        )


    def playItem(self, item, mimeType=None):
        if mimeType:
            item.setMimeType(mimeType)
            item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.__handle__, True, item)
        return True
