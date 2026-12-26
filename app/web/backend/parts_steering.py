"""The person's parts lists in the palette and MCP: safe names and colour names."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import settings

UNSAFE_NAME = re.compile(r"[^A-Za-z0-9 _.,()-]+")
NAME_CHARS = 60                       # longest inventory name shown to the model


def safe_name(name, limit: int = NAME_CHARS) -> str:
    """User-provided inventory name -> plain words: only [A-Za-z0-9 _.,()-], runs of anything else become a space."""
    return " ".join(UNSAFE_NAME.sub(" ", str(name or "")).split())[:limit].strip() or "unnamed"


@lru_cache(maxsize=2)
def _colour_names(library: str, toolkit_dir: str) -> dict[int, str]:
    """LDraw colour code -> name: the library's LDConfig.ldr, else the toolkit's Rebrickable mapping."""
    names: dict[int, str] = {}
    try:
        for line in (Path(library) / "LDConfig.ldr").read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"0\s+!COLOUR\s+(\S+)\s+CODE\s+(\d+)\b", line)
            if m:
                names.setdefault(int(m.group(2)), m.group(1).replace("_", " "))
    except OSError:
        pass
    try:
        data = json.loads((Path(toolkit_dir) / "ldraw_tools/data/rebrickable-colours.json").read_text(encoding="utf-8-sig"))
        entries = [(int(key), int(entry["ldraw"]), str(entry["name"])) for key, entry in (data.get("colours") or {}).items() if entry.get("name")]
        for rb, code, name in entries:          # same number on both sides first: Rebrickable 15 is LDraw 15 White
            if rb == code:
                names.setdefault(code, name)
        for _rb, code, name in entries:
            names.setdefault(code, name)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return names


def colour_name(code: int) -> str:
    return safe_name(_colour_names(str(settings.LDRAW_DIR), str(settings.TOOLKIT_DIR)).get(code) or f"Colour {code}")
