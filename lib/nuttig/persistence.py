# -*- coding: utf-8 -*-

##############################################################################
#
# --- IMPORT FIXED
#
# Addon: plugin.video.tube_er
# Module: persistence.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################





__all__ = ["dumpObject", "loadObject", "Persistent", "save"]





from pathlib import (
    Path
)
from os import replace
from tempfile import NamedTemporaryFile

from .addon import (
    getAddonProfile
)

from json import (
    dump,
    load
)





# json -------------------------------------------------------------------------

def dumpObject(obj, path):
    # Publish a complete document; failed serialization must leave the old file.
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            dump(obj, f)
        replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def loadObject(path, default=None):
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return load(f)
    return default


# ------------------------------------------------------------------------------
# Persistent

def save(func):
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        finally:
            self.__save__()
    return wrapper


class Persistent(object):

    def __init_subclass__(cls, **kwargs):
        cls.__path__ = Path(
            getAddonProfile(),
            getattr(cls, "__filename__", f"{cls.__name__.lower()}.json")
        )
        super(Persistent, cls).__init_subclass__(**kwargs)

    def __init__(self, *args, **kwargs):
        if not self.__path__.exists():
            super(Persistent, self).__init__(*args, **kwargs)
        else:
            with self.__path__.open("r", encoding="utf-8") as f:
                super(Persistent, self).__init__(load(f))

    def __save__(self):
        dumpObject(self, self.__path__)
