"""Add only the configured signed audio paths to Kodi's shared music sources."""
import os
from uuid import uuid4
from pathlib import Path
from xml.etree import ElementTree as ET


def ensure_sources(path: Path, origins: list[str], work: Path) -> bool:
    if path.is_symlink() or not origins:
        raise ValueError('Invalid source configuration')
    original = path.read_bytes() if path.exists() else None
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(original, parser) if original is not None else ET.Element('sources')
    if root.tag != 'sources' or len(root.findall('music')) > 1:
        raise ValueError('Unexpected sources.xml')
    music = root.find('music')
    if music is None:
        music = ET.SubElement(root, 'music')
    changed = False
    for i, origin in enumerate(origins):
        url = origin.rstrip('/') + '/tubeer-audio/'
        matches = [s for s in music.findall('source') if any(
            (p.text or '').strip().rstrip('/') == url.rstrip('/') for p in s.findall('path'))]
        suffix = ' 2' if i else ''
        name = '[ TUBE.ER ] : YATSE CONNECT' + suffix
        for match in matches:
            node = match.find('name')
            if node is not None and node.text == 'TUBE.ER · YATSE CONNECT' + suffix and len(match.findall('path')) == 1:
                node.text = name
                changed = True
        if any(s.findtext('allowsharing', 'true').strip().lower() == 'true' for s in matches):
            continue
        if matches:
            # Sharing a grouped source would expose unrelated paths.
            source = next((s for s in matches if len(s.findall('path')) == 1), None)
            if source is None:
                raise ValueError('Grouped source')
        else:
            source = ET.SubElement(music, 'source')
            names = {s.findtext('name') for s in music.findall('source')}
            if name in names:
                name += ' · ' + origin
            ET.SubElement(source, 'name').text = name
            ET.SubElement(source, 'path', pathversion='1').text = url
        sharing = source.find('allowsharing')
        if sharing is None:
            sharing = ET.SubElement(source, 'allowsharing')
        sharing.text = 'true'
        changed = True
    if not changed:
        return False

    ET.indent(root, space='    ')
    data = ET.tostring(root, encoding='utf-8') + b'\n'
    ET.fromstring(data)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = uuid4().hex.upper()
    if original is not None:
        with (work / f'SOURCES-{key}.XML.BAK').open('xb') as backup:
            os.fchmod(backup.fileno(), 0o600)
            backup.write(original)
            backup.flush()
            os.fsync(backup.fileno())
    staged = work / f'SOURCES-{key}.TMP'
    with staged.open('xb') as tmp:
        try:
            os.fchmod(tmp.fileno(), 0o600)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
                raise OSError('Sources changed concurrently')
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)
    return True


def configure():
    import xbmcgui
    import xbmcvfs
    from nuttig import localizedString
    from .connect_gateway import config
    from .data_paths import data_path

    try:
        gateway = config()
        if gateway is None:
            raise ValueError('Disabled')
        base, _, _, alternate = gateway
    except (ValueError, TypeError, AttributeError):
        status = 56292
    else:
        try:
            path = Path(xbmcvfs.translatePath('special://profile/sources.xml'))
            status = 56290 if ensure_sources(path, [v for v in (base, alternate) if v], data_path('BACKUPS', 'SOURCES')) else 56291
        except (OSError, ValueError, ET.ParseError, LookupError):
            status = 56293
    xbmcgui.Dialog().ok('TUBE.ER · YATSE CONNECT', localizedString(status))
