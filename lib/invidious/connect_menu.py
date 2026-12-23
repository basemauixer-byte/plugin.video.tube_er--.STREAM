"""Shared music directory data without video, database or HTTP dependencies."""


def bracket_label(title, color='limegreen'):
    return f'[B][COLOR white][[/COLOR][COLOR {color}]  {title}  [/COLOR][COLOR white]][/COLOR][/B]'


YOUTUBE_MUSIC_CHARTS = (
    (51000, 'PL4fGSI1pDJn6t3TXLGiiJdD-sZbrG3tG0'),
    (51001, 'PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i'),
    (51002, 'PL4fGSI1pDJn6_f5P3MnzXg9l3GDfnSlXa'),
    (51005, 'PL4fGSI1pDJn77aK7sAW2AT0oOzo5inWY8'),
    (51006, 'PL4fGSI1pDJn5LOptOQixqnzXNGjNXAgYY'),
    (51009, 'PL4fGSI1pDJn4yCNzulPkUbxgr4pl0gmI-'),
)
CHART_ART = {
    'PL4fGSI1pDJn6t3TXLGiiJdD-sZbrG3tG0': 'https://i.ytimg.com/vi/lcaqeadPvOc/hqdefault.jpg',
    'PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i': 'https://i.ytimg.com/vi/Ddm7VUgw5Vw/hqdefault.jpg',
    'PL4fGSI1pDJn6_f5P3MnzXg9l3GDfnSlXa': 'https://i.ytimg.com/vi/8g25GeJgxgs/hqdefault.jpg',
    'PL4fGSI1pDJn77aK7sAW2AT0oOzo5inWY8': 'https://i.ytimg.com/vi/aAkMkVFwAoo/hqdefault.jpg',
    'PL4fGSI1pDJn5LOptOQixqnzXNGjNXAgYY': 'https://i.ytimg.com/vi/znDgBy2mHbc/hqdefault.jpg',
    'PL4fGSI1pDJn4yCNzulPkUbxgr4pl0gmI-': 'https://i.ytimg.com/vi/SI7wbW6oIAg/hqdefault.jpg',
}
FEATURED = (
    ('THE GRAND JAM', 'PLN_hEP6fcji0'),
    ('LIKED - MUSIC', 'PLRrCni3xTSLA'),
    ('CHRISSIE HYNDE', 'PLMTXwhBIbm9E'),
    ('MENTALNI GYMNASTIKA', 'PLKhvXvuWCj3N-Zb6bEAgheZZxsc9HItOz'),
    ('=&retARDY peNALt/ED.NET', 'PLKhvXvuWCj3MD3oQaS3oTOKAL5jPMYyfE'),
)


def playlist_label(title):
    """Use regular letters for styled Unicode playlist names in Kodi fonts."""
    if title.isascii():
        return title
    from unicodedata import normalize

    return normalize('NFKC', title)


def menu_label(title, color='orange', *, music=False):
    bar = 'red' if music else 'white'
    return f'[COLOR {bar}]|[/COLOR][COLOR {color}]►[/COLOR][COLOR white][B]  {title.upper()}[/B][/COLOR]'
