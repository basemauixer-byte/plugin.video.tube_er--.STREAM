# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: session.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################

import xbmcaddon
from urllib.parse import urlsplit
from .backend import read_backend
from .tubehaus_api import TubeHausAPI


from concurrent.futures import (
    ThreadPoolExecutor
)

from requests import (
    RequestException,
    HTTPError,
    Session,
    Timeout
)

from nuttig import (
    localizedString,
    buildUrl
)





class IVSession(Session):
    def __init__(self, logger, headers=None):
        super(IVSession, self).__init__()
        self.logger = logger.getLogger(component="session")
        if headers:
            self.headers.update(headers)
        self.__pool__ = ThreadPoolExecutor()
        self.native = None
        self.backend = None

    def __setup__(self, backend=None):
        if self.native is not None:
            self.native.close()
        self.native = None
        self.backend = backend if backend is not None else read_backend()
        self.cookies.clear()
        t_str = xbmcaddon.Addon("plugin.video.tube_er").getSetting("session.timeout")
        timeout = float(t_str) if t_str else 10.0

        http_proxy = xbmcaddon.Addon("plugin.video.tube_er").getSetting("session.proxies.http")
        https_proxy = xbmcaddon.Addon("plugin.video.tube_er").getSetting("session.proxies.https")

        auth_enabled = self.backend.auth_enabled
        sid = self.backend.sid

        if timeout > 0.0:
            self.__timeout__ = (((timeout - (timeout % 3)) + 0.05), timeout)
        else:
            self.__timeout__ = None
        self.logger.info(f"{localizedString(41310)}: {self.__timeout__}")

        proxies = {}
        if http_proxy:
            proxies["http"] = http_proxy
        if https_proxy:
            proxies["https"] = https_proxy
        self.__proxies__ = proxies or None
        self.logger.info(f"HTTP PROXY CONFIGURED: {bool(self.__proxies__)}")

        if self.backend.kind == 'tubehaus':
            self.native = TubeHausAPI(self.backend.url, self.backend.username, self.backend.password,
                                      timeout=self.__timeout__ or (3, 30), proxies=self.__proxies__)
        elif auth_enabled and sid:
            self.cookies.set("SID", sid, domain=urlsplit(self.backend.url).hostname)
            self.logger.info("AUTHENTICATION : ENABLED")
        else:
            if "SID" in self.cookies:
                self.cookies.clear(domain="", path="/", name="SID")
            self.logger.info("AUTHENTICATION : DISABLED")

    def __stop__(self):
        self.__pool__.shutdown(cancel_futures=True)
        if self.native is not None:
            self.native.close()
        self.close()
        self.logger.info("stopped")

    def request(self, method, url, notify=True, expected_backend=None, **kwargs):
        self.logger.info(
            f"request: {method} {buildUrl(url, **(kwargs.get('params') or {}))}"
        )
        try:
            if expected_backend is not None and read_backend() != expected_backend:
                raise RequestException('Selected server account changed')
            if read_backend() != self.backend:
                self.__setup__()
            if expected_backend is not None and (self.backend != expected_backend or read_backend() != expected_backend):
                raise RequestException('Selected server account changed')
            if self.native is not None:
                return self.native.request(method, url, **kwargs)
            target, base = urlsplit(url), urlsplit(self.backend.url)
            if (target.scheme, target.hostname, target.port) != (base.scheme, base.hostname, base.port):
                if url == 'https://api.invidious.io/instances.json':
                    from requests import request
                    return request(method, url, timeout=self.__timeout__, **kwargs)
                raise RequestException('Request does not belong to the selected server')
            kwargs['allow_redirects'] = False
            return super(IVSession, self).request(
                method,
                url,
                # Original: timeout=self.__timeout__ (duplicated an explicit playback timeout).
                timeout=kwargs.pop('timeout', self.__timeout__),
                proxies=self.__proxies__,
                **kwargs
            )
        except RequestException as error:
            self.logger.error(error, notify=notify)
            if (not isinstance(error, Timeout)):
                raise error

    def __error__(self, result, notify=True):
        if (isinstance(result, dict) and (error := result.pop("error", None))):
            self.logger.error(error, notify=notify)
            return (True, result or None)
        return (False, result)

    def __get__(self, url, notify=True, **kwargs):
        try:
            if ((response := self.get(url, notify=notify, params=kwargs)) is not None):
                try:
                    resp_data = response.json()
                except ValueError:
                    self.logger.error(f"Invalid JSON / Server Error from: {url}", notify=notify)
                    try:
                        response.raise_for_status()
                    except HTTPError as error:
                        self.logger.error(error, notify=notify)
                    return None

                notified, result = self.__error__(resp_data, notify=notify)
                try:
                    response.raise_for_status()
                except HTTPError as error:
                    self.logger.error(error, notify=((not notified) and notify))
                    return None
                return result
        except RequestException as error:
            self.logger.error(error, notify=notify)
            return None

    def __post__(self, url, notify=True, **kwargs):
        try:
            if (response := self.post(url, notify=notify, **kwargs)) is not None:
                self.logger.info(f"__post__ response status: {response.status_code}")
                # Response headers can contain session credentials; never log them.

                response.raise_for_status()
                if response.status_code == 201 and not response.content:
                    return {"success": True}

                if response.text:
                    try:
                        resp_data = response.json()
                    except ValueError:
                        self.logger.error(f"Invalid JSON from POST: {url}", notify=notify)
                        try:
                            response.raise_for_status()
                        except HTTPError as error:
                            self.logger.error(error, notify=notify)
                        return None

                    notified, result = self.__error__(resp_data, notify=notify)
                    if notified:
                        return None
                    if isinstance(result, dict):
                        result.setdefault('success', True)
                    return result

                try:
                    response.raise_for_status()
                except HTTPError as error:
                    self.logger.error(error, notify=notify)
                    return None

                return {"success": True}
        except RequestException as error:
            self.logger.error(error, notify=notify)
            return None

    def __delete__(self, url, notify=True, **kwargs):
        try:
            if (response := self.delete(url, notify=notify, **kwargs)) is not None:
                try:
                    response.raise_for_status()
                except HTTPError as error:
                    self.logger.error(error, notify=notify)
                    return None
                return {"success": True}
        except RequestException as error:
            self.logger.error(error, notify=notify)
            return None

    def __map_get__(self, urls, **kwargs):
        def __pool_get__(url):
            try:
                return self.__get__(url, notify=False, **kwargs)
            except Exception:
                return None
        return self.__pool__.map(__pool_get__, urls)
