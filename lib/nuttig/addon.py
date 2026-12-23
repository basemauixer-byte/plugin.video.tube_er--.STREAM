# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: addon.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import re

import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon


from os.path import (
    join
)

# --- BEZPEČNÁ IMPLEMENTACE PROTI MEMORY LEAKŮM ---
# Zde cachujeme do slovníku pouze stringy, nevytváříme žádné globální instance
# třídy xbmcaddon.Addon(). Objekty se tvoří lokálně a garbage collector je
# bezpečně odstraní hned po ukončení funkce.

_CACHE = {}

def _get_info(key):
    if key not in _CACHE:
        _CACHE[key] = xbmcaddon.Addon().getAddonInfo(key)
    return _CACHE[key]

def getAddonId():
    return _get_info("id")

def getAddonName():
    return _get_info("name")

def getAddonVersion():
    return _get_info("version")

def getAddonPath():
    if "path" not in _CACHE:
        _CACHE["path"] = xbmcvfs.translatePath(_get_info("path"))
    return _CACHE["path"]

def getAddonIcon():
    if "icon" not in _CACHE:
        _CACHE["icon"] = xbmcvfs.translatePath(_get_info("icon"))
    return _CACHE["icon"]

def getAddonProfile():
    if "profile" not in _CACHE:
        _CACHE["profile"] = xbmcvfs.translatePath(_get_info("profile"))
    return _CACHE["profile"]

def getLanguage():
    return xbmc.getLanguage(xbmc.ISO_639_1) or "en"


def localizedString(id):
    if id < 30000: return xbmc.getLocalizedString(id)
    return xbmcaddon.Addon().getLocalizedString(id)


def maybeLocalize(value):
    if isinstance(value, int): return localizedString(value)
    return value


__media_path__ = join("resources", "media")


def getMediaPath(*args): return join(getAddonPath(), __media_path__, *args)
def getMedia(name, ext="png"): return getMediaPath(f"{name}.{ext}")
def pathExists(path): return xbmcvfs.exists(path)
def profileExists(): return pathExists(getAddonProfile())


def makeProfile():
    if not pathExists(profile := getAddonProfile()):
        return xbmcvfs.mkdirs(profile)
    return False


def clean_name(name):
    if not name: return ""
    name = re.sub(r"\[/?(B|COLOR[^]]*)\]", "", name)
    name = name.replace("|", " ")
    name = " ".join(name.split())
    return name.strip()


def openSettings():
    xbmcaddon.Addon().openSettings()

def getSetting(id, _type_=None):
    val = xbmcaddon.Addon().getSetting(id)
    if not val:
        if _type_ is bool: return False
        if _type_ in [int, float]: return 0
        return ""
    if _type_ is bool: return val.lower() == "true"
    if _type_ is int: return int(float(val))
    if _type_ is float: return float(val)
    return val

def setSetting(id, value, _type_=None):
    xbmcaddon.Addon().setSetting(id, str(value))


ICONINFO = xbmcgui.NOTIFICATION_INFO
ICONWARNING = xbmcgui.NOTIFICATION_WARNING
ICONERROR = xbmcgui.NOTIFICATION_ERROR


def __message__(message):
    if isinstance(message, Exception): return f"{message.__class__.__name__}: {message}"
    return maybeLocalize(message)


def notify(message, heading=None, icon=None, time=5000):
    if heading is None: heading = getAddonName()
    if icon is None: icon = getAddonIcon()
    xbmcgui.Dialog().notification(maybeLocalize(heading), __message__(message), icon=icon, time=time)


LOGDEBUG = xbmc.LOGDEBUG
LOGINFO = xbmc.LOGINFO
LOGWARNING = xbmc.LOGWARNING
LOGERROR = xbmc.LOGERROR


__icons__ = {LOGINFO: ICONINFO, LOGWARNING: ICONWARNING, LOGERROR: ICONERROR}


class Logger(object):
    DEBUG = LOGDEBUG
    INFO = LOGINFO
    WARNING = LOGWARNING
    ERROR = LOGERROR

    def __init__(self, id=None, component=""):
        self.id = id or getAddonId()
        self.name = (clean_name(getAddonName()) or self.id).upper()
        self.component = component
        self.__prefix__ = f"| {self.name} | -- | {self.component} | " if self.component else f"| {self.name} | -- | "

    def __notify__(self, message, level, time=5000):
        notify(message, icon=__icons__[level], time=time)

    def __log__(self, message, level, notify=False, **kwargs):
        message = __message__(message)
        xbmc.log(f"{self.__prefix__}{message}", level=level)
        if notify: self.__notify__(message, level, **kwargs)

    def debug(self, message): self.__log__(message, self.DEBUG)
    def info(self, message, **kwarsgs): self.__log__(message, self.INFO, **kwarsgs)
    def warning(self, message, **kwarsgs): self.__log__(message, self.WARNING, **kwarsgs)
    def error(self, message, **kwarsgs): self.__log__(message, self.ERROR, **kwarsgs)

    def getLogger(self, component=""):
        if component == self.component: return self
        if self.component: component = f"{self.component}.{component}"
        return Logger(self.id, component=component)
