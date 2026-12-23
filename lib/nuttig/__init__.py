# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: init.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################


from .persistence import (
    Persistent,
    dumpObject,
    loadObject,
    save
)

from .execute import (
    getApplicationProperty,
    containerRefresh,
    containerUpdate,
    getKodiLanguage,
    executeBuiltin,
    executeJSONRPC,
    setKodiSetting,
    activateWindow,
    addonInstalled,
    addonIsEnabled,
    getKodiSetting,
    getKodiVersion,
    setKodiVolume,
    getKodiVolume,
    addFavourite,
    addonEnabled,
    JSONRPCError,
    getInfoLabel,
    getCondition,
    getKodiMuted,
    getKodiName,
    playMedia,
    runScript,
    hasAddon
)

from .plugin import (
    Plugin,
    action
)

from .addon import (
    localizedString,
    getAddonVersion,
    getAddonProfile,
    profileExists,
    maybeLocalize,
    openSettings,
    getMediaPath,
    getAddonName,
    getAddonIcon,
    getAddonPath,
    makeProfile,
    getLanguage,
    clean_name,
    pathExists,
    setSetting,
    getSetting,
    getAddonId,
    getMedia,
    notify,
    Logger,
    ICONWARNING,
    LOGWARNING,
    ICONERROR,
    LOGDEBUG,
    LOGERROR,
    ICONINFO,
    LOGINFO
)

from .url import (
    parseQuery,
    parseValue,
    urlReplace,
    buildUrl
)

from .gui import (
    browseDialog,
    selectDialog,
    contextMenu,
    browseFiles,
    getWindowId,
    yesnoDialog,
    inputDialog,
    busyDialog,
    infoDialog,
    ListItem,
    okDialog
)
