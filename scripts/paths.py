"""Where the kit reads code from (ROOT) and where it reads and writes customer files (WORK).

ROOT is the kit itself: a repo checkout or an installed plugin. WORK holds config/, exports/, generated/.
  * COLLIBRA_KIT_WORK, if set
  * else the current directory, when it has config/mapping.yaml or the kit is an installed plugin
  * else ROOT (running from a repo checkout)
Installed plugins are replaced on update, so nothing is ever written under them.
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def installed(path: pathlib.Path = ROOT) -> bool:
    s = str(path.resolve())
    return "/.snowflake/cortex/plugins/" in s or "/remote-cache/" in s


def work_dir() -> pathlib.Path:
    if os.environ.get("COLLIBRA_KIT_WORK"):
        return pathlib.Path(os.environ["COLLIBRA_KIT_WORK"]).expanduser().resolve()
    cwd = pathlib.Path.cwd()
    if (cwd / "config" / "mapping.yaml").exists() or installed():
        return cwd
    return ROOT


WORK = work_dir()
MAPPING = WORK / "config" / "mapping.yaml"
EXPORTS = WORK / "exports"
GENERATED = WORK / "generated"


def writable(path: str | pathlib.Path) -> pathlib.Path:
    """Return path as a Path, refusing locations inside an installed plugin."""
    p = pathlib.Path(path).expanduser().resolve()
    if installed() and (p == ROOT or ROOT in p.parents):
        sys.exit(f"refusing to write inside the installed plugin ({p}). Run from your working directory "
                 f"(the one holding config/mapping.yaml) or set COLLIBRA_KIT_WORK.")
    p.mkdir(parents=True, exist_ok=True) if not p.suffix else p.parent.mkdir(parents=True, exist_ok=True)
    return p
