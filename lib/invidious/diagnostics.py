"""Session-only measurements of operations the user or skin already requested."""
import json
import math
import re
import time
from functools import wraps

PREFIX = 'TubeEr.Diagnostics.'
WIDGETS = {'feed': 56229, 'resume': 56230, 'recommendations': 56231,
           'music': 56232, 'library': 56233}
SOURCES = {'search': {'cache', 'memory', 'server'},
           'playback': {'server', 'local', 'service'}, 'widget': WIDGETS}
STATUSES = {'ready': 45814, 'empty': 45815, 'error': 45816, 'unavailable': 45817}
STAGES = {'wait': 56225, 'metadata': 56226, 'prepare': 56227}


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _error_name(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', value) else ''


def record_event(kind, source, status, seconds, error='', *, stages=None):
    # Diagnostics must never affect the operation they observe.
    try:
        import xbmcgui
        if source not in SOURCES.get(kind, ()) or status not in STATUSES or not _seconds(seconds):
            return
        event = {'source': source, 'status': status, 'seconds': round(seconds, 3),
                 'time': int(time.time()), 'error': _error_name(error)}
        if kind == 'playback' and stages:
            event['stages'] = {key: round(stages[key], 3) for key in STAGES
                               if key in stages and _seconds(stages[key])}
        xbmcgui.Window(10000).setProperty(PREFIX + kind, json.dumps(event))
    except Exception:
        pass


def read_event(kind):
    try:
        import xbmcgui
        if kind not in SOURCES:
            return {}
        raw = xbmcgui.Window(10000).getProperty(PREFIX + kind)
        if not raw or len(raw) > 1024:
            return {}
        event = json.loads(raw)
        if (not isinstance(event, dict) or event.get('source') not in SOURCES[kind]
                or event.get('status') not in STATUSES
                or not all(_seconds(event.get(key)) for key in ('time', 'seconds'))):
            return {}
        return event
    except Exception:
        return {}


def track_widget(source, *, require_widgets=False, skip_preview=False):
    """Time an existing route, including its Kodi directory finalization."""
    def decorate(func):
        @wraps(func)
        def measured(self, **kwargs):
            if ((require_widgets and str(kwargs.get('widgets', '')).lower() != 'true')
                    or (skip_preview and str(kwargs.get('preview', '')).lower() == 'true')):
                return func(self, **kwargs)
            start = time.perf_counter()
            try:
                result = func(self, **kwargs)
            except Exception as error:
                record_event('widget', source, 'error', time.perf_counter() - start, type(error).__name__)
                raise
            record_event('widget', source, 'ready' if result else 'unavailable', time.perf_counter() - start)
            return result
        return measured
    return decorate


def show_diagnostics():
    import xbmcgui
    from nuttig import localizedString as label
    sources = {'server': 56228, 'local': 45811, 'service': 45812,
               'cache': 45813, 'memory': 45813, **WIDGETS}
    lines = [label(56234)]
    for kind, title in (('playback', 45804), ('widget', 56224), ('search', 45805)):
        event = read_event(kind)
        lines.extend(['', f'[B][COLOR limegreen][ {label(title)} ][/COLOR][/B]'])
        if not event:
            lines.append(label(45807))
            continue
        color = 'limegreen' if event['status'] == 'ready' else 'orange'
        status = label(STATUSES[event['status']])
        lines.append(f"[COLOR orange]►[/COLOR] {label(sources[event['source']])}  |  "
                     f"[COLOR {color}]{status}[/COLOR]  |  [B]{event['seconds']:.2f} s[/B]")
        stages = event.get('stages')
        if kind == 'playback' and isinstance(stages, dict):
            for key, title_id in STAGES.items():
                if _seconds(stages.get(key)):
                    lines.append(f"  {label(title_id)}: {stages[key]:.2f} s")
        age = max(0, int(time.time() - event['time']))
        lines.append(label(45808).format(age))
        if error := _error_name(event.get('error')):
            lines.append(error)
    xbmcgui.Dialog().textviewer(label(56223), '\n'.join(lines), usemono=False)
