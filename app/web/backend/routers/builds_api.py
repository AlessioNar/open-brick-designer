"""Builds: create, list, open, rename, delete; the generators; import a model file.

A build is a model project with versions (see builds.py). Its draft lives in routers/workspace_api.py and editor.py.
"""
from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import build_worker
import builds
import gallery
import sandbox
import settings
from store import get_store
from .common import not_found

router = APIRouter()
MAX_IMPORT_BYTES = 16 * 1024 * 1024
_generators: dict[str, Any] = {}


async def _worker(payload: dict) -> dict:
    try:
        reply = await build_worker.get_worker().request(payload)
    except build_worker.WorkerBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    except build_worker.WorkerTimeout as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from None
    except build_worker.WorkerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    if reply.get("error"):
        raise HTTPException(status_code=422, detail=reply["error"])
    return reply


def _check(store, build_id: str) -> dict:
    if not builds.valid(store, build_id):
        not_found("no such build")
    return builds.get(store, build_id) or not_found("no such build")


@router.delete("/api/builds/{build_id}")
async def builds_delete(build_id: str):
    """Delete a build: every version file (with its preview, parts list, GLB) and its folder (draft, proposals,
    editor work) and quick-change history."""
    from .models_gallery import delete_model_file      # lazy: that router imports builds too
    store = get_store()
    record = _check(store, build_id)
    chats = [c for c in store.list_chats() if c.get("build_id") == build_id or c["id"] in record.get("chats", [])]
    deleted = []
    for entry in builds.versions(build_id):
        if entry["path"].is_file() and not entry["path"].is_symlink():
            for attempt in range(60):           # a fresh version may still be rendering its preview: wait up to 30 s
                try:
                    deleted += delete_model_file(entry["path"])
                    break
                except HTTPException as exc:
                    if exc.status_code != 409 or attempt == 59:
                        raise
                    await asyncio.sleep(0.5)
    folder = builds.dir_of(store, build_id)
    if folder.is_dir() and not folder.is_symlink() and folder.resolve().parent == store.builds_dir.resolve():
        shutil.rmtree(folder)
    builds.forget(store, build_id)
    for chat in chats:
        if chat.get("build_id") != build_id:
            continue
        if all("_fast_path" in m for m in store.messages(chat["id"])):       # only quick changes: the build's own history
            store.delete_chat(chat["id"])
        else:                                                                # an old agent chat stays on disk
            store.update_chat(chat["id"], build_id=None)
    return {"deleted": deleted}


def _detail(store, slug: str) -> dict:
    record = builds.get(store, slug) or not_found("no such build")
    index = builds.Index(store)
    rows = builds.version_rows(store, slug, index=index)
    gallery.ensure_artifacts(r_path for r_path in (settings.GENERATED_DIR / r["file"] for r in rows[-3:]) if r_path.is_file())
    source = dict(record.get("source") or {"kind": "empty"})
    if source["kind"] == "empty" and rows:
        source["kind"] = rows[0]["origin"]
    summary = builds.summary(store, slug, {**record, "source": source}, index, builds.group_versions())
    latest = rows[-1] if rows else None
    return {"build": summary, "versions": rows, "source": source,
            "settings_open": bool(latest) and source.get("generator") is not None,
            "latest_from_generator": bool(latest) and latest["origin"] == "generator",
            "pending": any(r["status"] in ("queued", "rendering") or r["bom_status"] in ("queued", "rendering") for r in rows)}


@router.get("/api/builds")
async def builds_list():
    # File scanning runs in threads so it never stalls other requests; the background
    # renders are queued from the event loop, which ensure_artifacts needs.
    items = await asyncio.to_thread(_build_items)
    gallery.ensure_artifacts(settings.GENERATED_DIR / b["latest"]["file"] for b in items[:60]
                             if b["latest"] and (settings.GENERATED_DIR / b["latest"]["file"]).is_file())
    return await asyncio.to_thread(_builds_payload, items)


def _build_items() -> list[dict]:
    store = get_store()
    index, groups = builds.Index(store), builds.group_versions()
    items = []
    for slug in builds.all_slugs(store):
        record = builds.get(store, slug, index)
        if record is None:
            continue
        item = builds.summary(store, slug, record, index, groups)
        if item["source"]["kind"] == "empty" and item["latest"]:
            item["source"] = {**item["source"], "kind": builds.origin_of(store, slug, builds.versions(slug, groups)[0]["path"], index)}
        items.append(item)
    items.sort(key=lambda b: b["updated_at"], reverse=True)
    return items


def _builds_payload(items: list[dict]) -> dict:
    return {"builds": items, "pending": sum(1 for b in items if b["pending"])}


class NewBuild(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    source: Optional[dict[str, Any]] = None


@router.post("/api/builds", status_code=201)
async def builds_create(body: NewBuild):
    store = get_store()
    source = body.source if body.source and body.source.get("kind") in builds.SOURCE_KINDS else None
    slug, _record = builds.create(store, body.title or "", source)
    return _detail(store, slug) | {"id": slug}


@router.get("/api/builds/{build_id}")
async def builds_get(build_id: str):
    store = get_store()
    _check(store, build_id)
    return _detail(store, build_id)


class BuildPatch(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@router.patch("/api/builds/{build_id}")
async def builds_rename(build_id: str, body: BuildPatch):
    store = get_store()
    _check(store, build_id)
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(422, "The title cannot be empty")
    builds.update(store, build_id, title=title[:120])
    return _detail(store, build_id)


# --- generators ------------------------------------------------------------------------------

@router.get("/api/generators")
async def generators_list():
    """The generator registry with each one's JSON-schema params, and the colour names the forms offer."""
    if "reply" not in _generators:
        reply = await _worker({"op": "generators"})
        seen, colours = set(), []
        for name, code in reply["colours"].items():       # one primary name per code, like colours.colour_names()
            if code not in seen:
                seen.add(code)
                colours.append({"name": name, "code": code})
        _generators["reply"] = {"generators": reply["generators"], "colours": colours}
    return _generators["reply"]


def forget_generators() -> None:
    """Drop the cached registry reply: a template was saved or removed."""
    _generators.clear()


class GenerateRequest(BaseModel):
    generator: str = Field(max_length=70, pattern=r"^(?:template:)?[A-Za-z0-9_-]+$")      # a generator, or template:<id>
    params: dict[str, Any] = Field(default_factory=dict)


def _first_error(reply: dict) -> str:
    errors = [d for d in reply.get("diagnostics", []) if d.get("severity") == "error"]
    return "; ".join(str(d.get("message") or d)[:200] for d in errors[:3]) or "The generator's model did not pass its checks"


# --- import --------------------------------------------------------------------

class ImportRequest(BaseModel):
    filename: str = Field(max_length=200)
    content: str


@router.post("/api/builds/{build_id}/import")
async def builds_import(build_id: str, body: ImportRequest):
    """Save an uploaded .mpd/.ldr as the build's next version."""
    store = get_store()
    _check(store, build_id)
    suffix = Path(body.filename).suffix.lower()
    if suffix not in (".mpd", ".ldr"):
        raise HTTPException(422, "Import an .mpd or .ldr file")
    data = body.content.encode("utf-8")
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "This model file is too large to import")
    if not re.search(r"^\s*1\s+-?\d+\s", body.content, re.MULTILINE):
        raise HTTPException(422, "This file has no parts (no LDraw type 1 lines)")
    builds.ensure(store, build_id)
    settings.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    target = settings.GENERATED_DIR / f"{build_id}-v{builds.next_version(build_id)}{suffix}"
    target.write_bytes(data)
    sandbox.give_to_agent(target)
    record = builds.get(store, build_id) or {}
    builds.record_version(store, build_id, record.get("title") or build_id, target, "import", [],
                          source={"kind": "import", "filename": Path(body.filename).name[:120]})
    gallery.ensure_artifacts([target])
    return {"version": int(re.search(r"-v(\d+)", target.stem).group(1)), "file": target.name}


def attached_chat(store, build_id: str) -> dict:
    """The build's saved quick-change history, a chat record created on first use."""
    record = builds.ensure(store, build_id)
    attached = [c for c in (store.get_chat(i) for i in record["chats"]) if c and c.get("build_id") == build_id]
    if attached:
        return max(attached, key=lambda c: c["updated_at"])
    chat = store.create_chat(build_id=build_id)
    builds.attach_chat(store, build_id, chat["id"])
    return chat
