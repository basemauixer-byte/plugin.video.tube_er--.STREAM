# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: service.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

from contextlib import ExitStack

import xbmcaddon
import xbmcgui


from invidious.instance import (
    IVInstance
)

from invidious.folders import (
    getFolders
)

from invidious.search import (
    IVSearch
)
from invidious.feed import (
    IVFeed
)

from invidious.interface import filter_folders
from invidious.backend import read_backend

from nuttig import (
    containerRefresh,
    makeProfile,
    getSetting
)

from iapc import (
    Service,
    public
)





class IVService(Service):

    def __init__(self, *args, **kwargs):
        super(IVService, self).__init__(*args, **kwargs)
        makeProfile()
        # TUBEHAUS :: Separate cast receiver lifecycle.
        self.__tubehaus__ = None
        self.__watch_history__ = None
        self.__folders__ = {}
        self.__instance__ = IVInstance(self.logger)
        self.__search__ = IVSearch(self.logger, self.__instance__)
        self.__feed__ = IVFeed(self.logger, self.__instance__)

    def __setup__(self):
        self.__folders__.clear()
        xbmcgui.Window(10000).clearProperty('TubeEr_GlobalSearchCache')
        self.__instance__.__setup__()
        self.__search__.__setup__()
        self.__feed__.__setup__()

    def __stop__(self):
        # The local MPD server belongs to this service; do not leave its thread alive.
        from invidious.dash_builder import stop_httpd
        # ExitStack runs every cleanup even if an earlier component raises.
        with ExitStack() as cleanup:
            cleanup.callback(self.logger.info, "stopped")
            cleanup.callback(self.__folders__.clear)
            cleanup.callback(self.__instance__.__stop__)
            cleanup.callback(self.__search__.__stop__)
            cleanup.callback(self.__feed__.__stop__)
            if self.__watch_history__ is not None:
                cleanup.callback(self.__watch_history__.stop)
            cleanup.callback(stop_httpd)

    def serve_forever(self, timeout):
        # IAPC has registered methods before entering this hook. Expose actual readiness
        # so diagnostics do not send a request before the notification listener is ready.
        window = xbmcgui.Window(10000)
        from invidious.connect_fast import start_pages
        stop_pages = start_pages(self.__instance__, window)
        window.setProperty('tubeer.connect.tags', '1')
        window.setProperty('tubeer.connect.plan', '1')
        window.setProperty('tubeer.service.ready', 'true')
        self.logger.info('ready')
        try:
            return super(IVService, self).serve_forever(timeout)
        finally:
            window.clearProperty('tubeer.service.ready')
            window.clearProperty('tubeer.connect.tags')
            window.clearProperty('tubeer.connect.plan')
            window.clearProperty('tubeer.connect.resume')
            stop_pages()

    def start(self, **kwargs):
        self.logger.info("starting...")
        self.__setup__()
        from invidious.watch_history import PlaybackHistory
        self.__watch_history__ = PlaybackHistory(self.__instance__).start()
        # TUBEHAUS :: Original lifecycle retained below; always stop the receiver.
        # self.serve(**kwargs)
        # self.__stop__()
        try:
            from tubehaus_bridge import start_bridge
            self.__tubehaus__ = start_bridge(self.logger)
        except Exception:
            self.logger.warning("TUBEHAUS :: Receiver could not start; addon continues")
        try:
            self.serve(**kwargs)
        finally:
            try:
                if self.__tubehaus__ is not None:
                    self.__tubehaus__.stop()
            finally:
                self.__stop__()

    def onSettingsChanged(self):
        # TUBEHAUS :: Cancel the old session before loading new settings.
        if self.__tubehaus__ is not None:
            self.__tubehaus__.changed()
        self.__setup__()
        containerRefresh()


    @public
    def folders(self, *paths):
        # folders = self.__folders__.setdefault(paths, getFolders(*paths))
        # result = []
        # for folder in folders:
        #     setting = folder.get("setting")
        #     if not setting:
        #         result.append(folder)
        #     else:
        #
        #         # --- STARÁ IMPLEMENTACE
        #         #
        #         # val = xbmcaddon.Addon("plugin.video.tube_er").getSetting(setting)
        #
        #         # --- NOVÁ IMPLEMENTACE
        #         #
        #         from nuttig import getSetting
        #         val = getSetting(setting)
        #
        #         is_enabled = (val.lower() == "true") if val else False
        #         if is_enabled:
        #             result.append(folder)
        # return result

        folders = self.__folders__.get(paths)
        if folders is None:
            folders = getFolders(*paths)
            self.__folders__[paths] = folders
        return filter_folders(folders, lambda key: 'true' if key == 'auth.enabled' and read_backend().kind == 'tubehaus' else getSetting(key), root=not paths)



def main():
    # Release the Monitor and its Players before Kodi tears down this interpreter.
    service = IVService()
    service.start(
        instance=service.__instance__,
        search=service.__search__,
        feed=service.__feed__
    )


if __name__ == "__main__":
    main()
