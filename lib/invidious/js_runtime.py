"""Resolve JavaScript engines for playback and diagnostics."""
import os
import subprocess

import xbmcvfs

_LEGACY_ROOT = "special://masterprofile/addon_data/script.module.js_runtimes/"
_ENGINES = {"deno": "deno", "quickjs": "qjs"}


def runtime_candidates(engine):
    try:
        from yatser_runtimes import get_runtime_paths
        path = get_runtime_paths().get(engine)
    except (ImportError, OSError):
        path = None
    if path:
        yield "YATS.ER", path
    suffix = ".exe" if os.name == "nt" else ""
    yield "script.module.js_runtimes", xbmcvfs.translatePath(
        f"{_LEGACY_ROOT}{engine}/{_ENGINES[engine]}{suffix}")


def runtime_works(engine, path):
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        return False
    command = "eval" if engine == "deno" else "-e"
    try:
        result = subprocess.run([path, command, "console.log('js_ok')"],
                                capture_output=True, text=True, errors="replace", timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "js_ok"


def pick_runtimes(mode, logger=None):
    if mode == "qjs":
        mode = "quickjs"
    runtimes = {}
    for engine in _ENGINES:
        if mode not in ("auto", engine):
            continue
        for source, path in runtime_candidates(engine):
            if runtime_works(engine, path):
                runtimes[engine] = {"path": path}
                if logger:
                    logger.info(f"JS ENGINE - {engine.upper()} READY [{source}]")
                break
    return runtimes
