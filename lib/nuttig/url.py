# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module:  url.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################





__all__ = ["parseQuery", "buildUrl", "urlReplace"]





from urllib.parse import (
    urlunsplit,
    parse_qsl,
    urlencode,
    urlsplit
)





# parseQuery -------------------------------------------------------------------

__parse_consts__ = {
    "none": None,
    "true": True,
    "false": False
}

def parseValue(value):
    try:
        return __parse_consts__[value.lower()]
    except KeyError:
        return value

def parseQuery(query):
    return {
        k: parseValue(v)
        for k, v in parse_qsl(query.lstrip("?"))
    }


#  buildUrl --------------------------------------------------------------------

def buildUrl(*args, **kwargs):
    url = "/".join(args)
    return "?".join((url, urlencode(kwargs))) if kwargs else url


#  urlReplace ------------------------------------------------------------------

def urlReplace(url, **kwargs):
    return urlunsplit(urlsplit(url)._replace(**kwargs))
