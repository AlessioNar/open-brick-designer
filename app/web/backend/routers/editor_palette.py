"""Palette routes for the editor: the colour table and a part search.

Searches go through the toolkit CLI. Owned quantities are the person's whole collection, used quantities come from the
draft's used rows (state.json), so "available" is owned minus used and is never stored.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException

import parts_steering
import sandbox
import collection_store
import settings
import toolkit
import workspace
from store import get_store
from .editor import MAX_ROWS, _key, _session

router = APIRouter()

TIMEOUT = 120
MAX_RESULTS = 50
EXCLUDED_COLOURS = {16, 24}          # "main colour" and "edge colour" are not colours a person picks
COLOUR_LINE = re.compile(r"0\s+!COLOUR\s+(\S+)\s+CODE\s+(\d+)\s+VALUE\s+(#[0-9A-Fa-f]{6})")


@lru_cache(maxsize=2)
def _colour_table(library: str) -> tuple[tuple[int, str, str], ...]:
    rows: dict[int, tuple[int, str, str]] = {}
    try:
        for line in (Path(library) / "LDConfig.ldr").read_text(encoding="utf-8", errors="replace").splitlines():
            m = COLOUR_LINE.match(line.strip())
            if m and int(m.group(2)) not in EXCLUDED_COLOURS:
                code = int(m.group(2))
                rows.setdefault(code, (code, m.group(1).replace("_", " "), m.group(3).upper()))
    except OSError:
        pass
    return tuple(sorted(rows.values()))


def colours() -> list[dict]:
    """Every colour of the LDraw table the editor accepts: code, name, hex swatch."""
    return [{"code": c, "name": n, "hex": h} for c, n, h in _colour_table(str(settings.LDRAW_DIR))]


def part_key(part: str) -> str:
    return str(part).strip().casefold().removesuffix(".dat")


def used_map(used_rows) -> dict[tuple[str, int], int]:
    used: dict[tuple[str, int], int] = {}
    for part, colour, qty in (used_rows or [])[:MAX_ROWS]:
        key = (part_key(part), colour)
        used[key] = used.get(key, 0) + qty
    return used


def palette_items(parts: list[dict], owned: dict, used: dict, mode: str) -> list[dict]:
    """Group search hits (part, description) with per-colour owned, used and available."""
    items = []
    for hit in parts:
        key = part_key(hit["part"])
        rows = []
        if mode != "off":
            for (part, colour), qty in sorted(owned.items()):
                if part == key:
                    in_use = used.get((part, colour), 0)
                    rows.append({"colour": colour, "name": parts_steering.colour_name(colour), "owned": qty,
                                 "used": in_use, "available": max(qty - in_use, 0)})
        available = sum(r["available"] for r in rows)
        items.append({"part": key, "ref": f"{key}.dat", "description": hit["description"], "colours": rows,
                      "in_inventory": bool(rows),
                      "owned_total": sum(r["owned"] for r in rows) if mode != "off" else None,
                      "available_total": available if mode != "off" else None,
                      "used_up": mode != "off" and bool(rows) and available == 0})
    return items


async def _cli(store, key: str, arguments: list[str]) -> dict:
    result = await sandbox.run(["./ldraw-agent", *arguments], cwd=toolkit.workspace(store, key),
                               timeout=TIMEOUT, env_extra=toolkit.environment())
    if result.timed_out or result.exit_code is None:
        raise HTTPException(504, "The part search timed out")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise HTTPException(500, f"The part search did not report JSON (exit code {result.exit_code}): {(result.stderr or result.stdout or "")[-300:]}") from None


def _known_colour(code: int) -> None:
    if code not in {c["code"] for c in colours()}:
        raise HTTPException(400, f"Colour {code} is not in the LDraw colour table")


@router.get("/api/editor/colours")
def editor_colours():
    return {"colours": colours()}


@router.get("/api/builds/{build_id}/editor/palette")
async def editor_palette(build_id: str, query: str = "", colour: Optional[int] = None,
                         inventory_only: bool = False, limit: int = 20):
    """Search parts by number or name. `inventory_only` searches the person's parts lists only."""
    store = get_store()
    key = _key(build_id)
    limit = max(1, min(limit, MAX_RESULTS))
    query = query.strip()[:200]
    _, signature = workspace.owned_parts()
    ids = ",".join(part.split(":")[0] for part in signature.split("|") if part)
    owned, _ = workspace.available_parts(build_id)         # minus what other models hold
    mode = "prefer" if ids else "off"                      # owned and used are shown, nothing is refused
    session = _session(store, key)
    used = used_map(session[1].get("used") if session else None)
    if inventory_only and (mode == "off" or not ids):
        raise HTTPException(400, "There are no parts lists in My Parts to search")
    if colour is not None:
        _known_colour(colour)
    hits: list[dict] = []
    if inventory_only:
        # 100 rows: the sandbox keeps 20k characters of output, more would be cut mid-JSON
        report = await _cli(store, key, ["inventory", "search", ids, "--limit", "100",
                                             "--json", *collection_store.cli_store_args(),
                                             *(["--colour", str(colour)] if colour is not None else []),
                                             *(["--", query] if query else [])])
        if report.get("error"):
            raise HTTPException(400, str(report["error"])[:300])
        seen: set[str] = set()
        for match in report.get("matches") or []:
            part = part_key(match["part"])
            if part not in seen:
                seen.add(part)
                hits.append({"part": part, "description": parts_steering.safe_name(match.get("description"), 80) if match.get("description") else ""})
    elif query:
        report = await _cli(store, key, ["search", "parts", "--limit", str(limit + 1), "--", query])
        if report.get("error"):
            raise HTTPException(400, str(report["error"])[:300])
        hits = [{"part": part_key(r["code"]), "description": r["description"]} for r in report.get("results") or []]
    items = palette_items(hits[:limit], owned, used, mode)
    if colour is not None:
        for item in items:
            item["colours"] = [c for c in item["colours"] if c["colour"] == colour]
    return {"mode": mode, "items": items, "more": len(hits) > limit}
