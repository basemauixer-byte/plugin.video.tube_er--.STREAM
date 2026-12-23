"""Lazy shared values for one directory render; standalone items stay fresh."""
from contextlib import contextmanager
from contextvars import ContextVar


_items = ContextVar('tube_er_directory_items', default=None)


@contextmanager
def directory_items():
    token = _items.set({})
    try:
        yield
    finally:
        _items.reset(token)


def value(key, load):
    values = _items.get()
    if values is None:
        return load()
    if key not in values:
        values[key] = load()
    return values[key]
