"""Filesystem locations used by the web app.

Everything defaults to the container layout (see Dockerfile); the env vars
exist so tests and local development can point them elsewhere.
"""
from __future__ import annotations

import os
from pathlib import Path

from leocad_render import DATA_DIR, GENERATED_DIR, OUTPUT_DIR

__all__ = [
    "DATA_DIR", "GENERATED_DIR", "CHATS_DIR", "OUTPUT_DIR", "INVENTORIES_DIR", "COLLECTION_EXPORT_DIR", "WEB_DIRS",
    "TEMPLATES_DIR", "CONFIG_DIR", "LDRAW_DIR", "INDEX_DIR", "STATIC_DIR",
    "VIEWER_DIR", "VIEWER_VENDOR_DIR", "PLAYER_VENDOR_DIR",
]

# Shared with the host (bind mount):
#   generated/          the model collection (flat): <name>.mpd|.ldr|.dat + <name>.png snapshot
#   chats/<chat-id>/    one folder per chat: chat.json, messages.jsonl, models.jsonl, renders/
#   output/<chat-id>/   an old chat's work folder (notes, plans, scratch files) — never served
#   inventories/        the user's parts inventories: <id>.json + the uploaded <id>.csv — never served
#   templates/          the person's own build templates (Make this a template): <id>.json — never served
CHATS_DIR = DATA_DIR / "chats"
INVENTORIES_DIR = Path(os.environ.get("LDRAW_NOVA_INVENTORIES_DIR", DATA_DIR / "inventories"))
TEMPLATES_DIR = Path(os.environ.get("LDRAW_NOVA_TEMPLATES_DIR", DATA_DIR / "templates"))
# With the collection on PostgreSQL: the derived JSON copy of it that the toolkit CLI reads (`--store`); never the original files.
COLLECTION_EXPORT_DIR = Path(os.environ.get("LDRAW_NOVA_COLLECTION_EXPORT_DIR", DATA_DIR / "collection-export"))

# Top-level folders of /data the web UI may serve. output/ is agent-only.
WEB_DIRS = ("generated",)

# LLM entries + API keys. A named volume, deliberately NOT under /data: agent
# code runs as another user and could otherwise read them.
CONFIG_DIR = Path(os.environ.get("LDRAW_NOVA_WEB_CONFIG_DIR", "/config"))

# Baked into the image.
LDRAW_DIR = Path(os.environ.get("LEOCAD_LIB", "/opt/ldraw/ldraw"))
INDEX_DIR = Path(os.environ.get("LDRAW_NOVA_INDEX_DIR", "/opt/index"))
STATIC_DIR = Path(os.environ.get("LDRAW_NOVA_WEB_STATIC_DIR", "/opt/web/static"))
VIEWER_DIR = Path(os.environ.get("LDRAW_NOVA_WEB_VIEWER_DIR", "/opt/web/viewer"))                   # viewer.html
VIEWER_VENDOR_DIR = Path(os.environ.get("LDRAW_NOVA_WEB_VIEWER_VENDOR_DIR", "/opt/web/viewer-vendor"))  # ldbi etc.
PLAYER_VENDOR_DIR = Path(os.environ.get("LDRAW_NOVA_WEB_PLAYER_VENDOR_DIR", "/opt/web/player-vendor"))  # ldraw-player

# The user's parts inventories: <id>.json (parsed) + <id>.csv (as uploaded). Under /data so it survives upgrades.

TOOLKIT_DIR = Path(os.environ.get("LDRAW_NOVA_TOOLKIT_DIR", "/opt/ldraw-nova"))
# The interpreter of the toolkit's own uv environment (the backend's Python lacks pyldraw3 and numpy).
TOOLKIT_PYTHON = Path(os.environ.get("LDRAW_NOVA_TOOLKIT_PYTHON") or TOOLKIT_DIR / ".venv/bin/python")


def eur_per_usd() -> float:
    """Exchange rate for the costs shown in euros. A fixed, editable estimate: prices come in dollars."""
    try:
        rate = float(os.environ.get("LDRAW_NOVA_EUR_PER_USD", ""))
    except ValueError:
        return 0.92
    return rate if rate > 0 else 0.92
