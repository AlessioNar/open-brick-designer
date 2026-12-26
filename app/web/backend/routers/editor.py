"""Editor routes: read, edit, undo and redo a build's draft plan; saving it as a version.

The plan is the source of truth and lives in the build's work folder:

    output/editor/plan.json     the plan being edited
    output/editor/state.json    revision, undo/redo history and the plan's used-piece rows
    output/editor/preview.mpd   the last successfully rebuilt MPD

The backend never imports the toolkit: every change goes through the toolkit's
`editor` action, run in a resident, warm toolkit process (build_worker's editor
worker; one sandboxed `ldraw-agent editor ...` process per call is the fallback
and what agents use). The action applies the edit operations, rebuilds the preview and commits the three files together — nothing is
written when the rebuild fails. Requests are serialised per build with a lock,
and a stale base revision is a 409 that carries the current revision.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import build_worker
import sandbox
import toolkit
import tools
import workspace
from store import get_store
from .common import not_found

router = APIRouter()

TIMEOUT = 600
MAX_EDITS = 100
MAX_ROWS = 5000
MAX_PLAN_BYTES = 5_000_000
# Editor operations run in a resident toolkit process (see build_worker.get_editor_worker): the CLI pays seconds of
# start-up and library loading on every call. LDRAW_NOVA_EDITOR_WORKER=0 goes back to one CLI process per call.
EDITOR_WORKER = os.environ.get("LDRAW_NOVA_EDITOR_WORKER", "1") != "0"
CLI_OPTIONS = {"--plan": "plan", "--state": "state", "--mpd": "mpd", "--base-revision": "base_revision",
               "--edits": "edits", "--from": "source",
               "--from-mpd": "from_mpd", "--name": "name", "--role-edit": "role_edit"}

EMPTY_PLAN = {"version": 1, "author": "LDraw Nova editor", "sections": [
    {"name": "model.ldr", "description": "Manual editor model", "steps": [[]]}]}

_locks: dict[str, asyncio.Lock] = {}


def _lock(key: str) -> asyncio.Lock:
    return _locks.setdefault(key, asyncio.Lock())


def _paths(store, key: str):
    folder = store.work_dir(key) / "editor"
    return folder, folder / "plan.json", folder / "state.json", folder / "preview.mpd"


def _session(store, key: str):
    """(plan, state, preview text), or None when the build has no editor plan."""
    _, plan_path, state_path, mpd_path = _paths(store, key)
    if not (plan_path.is_file() and state_path.is_file() and mpd_path.is_file()):
        return None
    try:
        return (json.loads(plan_path.read_text(encoding="utf-8")),
                json.loads(state_path.read_text(encoding="utf-8")),
                mpd_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _key(build_id: str) -> str:
    """The workspace key of a build that exists."""
    store = get_store()
    key = store.build_key(build_id)
    if not store.valid_id(key) or not store.chat_dir(key).is_dir():
        not_found("no such build")
    return key


def _used(rows) -> dict:
    """The parts the plan uses, as [{part, colour, used}]."""
    return {"rows": [{"part": part, "colour": colour, "used": used} for part, colour, used in (rows or [])[:MAX_ROWS]]}


def _view(store, key: str) -> dict:
    session = _session(store, key)
    if session is None:
        not_found("no editor plan for this build")
    plan, state, preview = session
    return {"plan": plan,
            "revision": state.get("revision", 0),
            "undo_depth": len(state.get("undo") or []),
            "redo_depth": len(state.get("redo") or []),
            "name": state.get("name"),
            "warnings": state.get("warnings") or [],
            "mpd": preview,
            "parts": _used(state.get("used"))}


def _delta_view(store, key: str, report: dict) -> Optional[dict]:
    """The small answer to an edit, undo or redo: the splices of the plan's steps that changed (see the toolkit's
    `plan_delta`), the new revision and depths and the parts table. None when the report has no delta (the plan's
    shape changed, or an older toolkit): the caller sends the whole view. The preview MPD is not part of it; it is on
    disk, and the canvas draws from the changed entries."""
    if report.get("delta") is None or "revision" not in report:
        return None
    return {"delta": True, "revision": report["revision"], "undo_depth": report.get("undo_depth", 0),
            "redo_depth": report.get("redo_depth", 0), "splices": report["delta"],
            "parts": _used(report.get("used"))}


def _outcome(report: dict, exit_code: int) -> dict:
    """Translate the CLI's report into an HTTP response or exception."""
    if report.get("ok"):
        return report
    if report.get("conflict"):
        raise HTTPException(409, {"detail": report.get("error") or "The plan changed elsewhere; reload and retry",
                                  "revision": report.get("revision")})
    detail: dict[str, Any] = {"detail": report.get("error") or f"editor operation failed (exit code {exit_code})"}
    if report.get("short") is not None:
        detail["short"] = report["short"]
    raise HTTPException(400, detail)


def _request(arguments: list[str]) -> dict:
    """The CLI arguments of one editor action as the worker's request object."""
    request: dict[str, Any] = {"op": "editor", "action": arguments[0]}
    for flag, value in zip(arguments[1::2], arguments[2::2]):
        request[CLI_OPTIONS[flag]] = int(value) if flag == "--base-revision" else value
    return request


async def _run(store, key: str, arguments: list[str]) -> dict:
    if EDITOR_WORKER:
        work = store.work_dir(key)           # the CLI path gets this from toolkit.workspace
        work.mkdir(parents=True, exist_ok=True)
        sandbox.give_to_agent(work)
        try:
            reply = await build_worker.get_editor_worker().request(_request(arguments), timeout=TIMEOUT)
        except build_worker.WorkerTimeout:
            raise HTTPException(504, "The editor operation timed out") from None
        except build_worker.WorkerError:
            reply = None                    # busy or crashed: this call goes through the CLI, the next restarts the worker
        if reply is not None and "exit_code" in reply:      # an older toolkit does not know the op: use the CLI
            return reply
    return await _run_cli(store, key, arguments)


async def _run_cli(store, key: str, arguments: list[str]) -> dict:
    # The report carries the whole plan and MPD, which the sandbox's 20,000-character stdout cap
    # truncates for models of a few hundred parts, so read it from a file the tool writes.
    cwd = toolkit.workspace(store, key)
    report_path = store.work_dir(key) / f".editor-report-{uuid.uuid4().hex}.json"
    result = await sandbox.run(["./ldraw-agent", "editor", "--report", str(report_path), *arguments],
                               cwd=cwd, timeout=TIMEOUT, env_extra=toolkit.environment())
    if result.timed_out or result.exit_code is None:
        report_path.unlink(missing_ok=True)
        raise HTTPException(504, "The editor operation timed out")
    try:
        text = report_path.read_text(encoding="utf-8") if report_path.is_file() else result.stdout
        return json.loads(text)
    except (json.JSONDecodeError, OSError):
        raise HTTPException(500, f"The editor tool did not report JSON (exit code {result.exit_code})") from None
    finally:
        report_path.unlink(missing_ok=True)


class EditorEdits(BaseModel):
    edits: list[dict[str, Any]] = Field(max_length=MAX_EDITS)
    base_revision: int
    delta: bool = False               # answer with the difference (see _delta_view) instead of the whole plan and preview


class EditorRevision(BaseModel):
    base_revision: Optional[int] = None
    delta: bool = False


def _arguments(store, key: str, action: str, base_revision: Optional[int] = None) -> list[str]:
    _, plan_path, state_path, mpd_path = _paths(store, key)
    arguments = [action, "--plan", str(plan_path), "--state", str(state_path), "--mpd", str(mpd_path)]
    if base_revision is not None:
        arguments += ["--base-revision", str(base_revision)]
    return arguments


_warmed: dict[str, int] = {}      # workspace key -> id of the editor worker that was told to warm up for it


def warm(store, key: str) -> None:
    """Start the editor worker (library load) and have it load the geometry of the plan's part types, in the
    background, once per worker: the first edit and snap of a session then do not pay for them. Needs a running loop."""
    if not EDITOR_WORKER:
        return
    try:
        worker = build_worker.get_editor_worker()
        if _warmed.get(key) == id(worker):
            return
        _warmed[key] = id(worker)
        request = {"op": "editor", "action": "warm", "plan": str(_paths(store, key)[1])}

        async def go():
            try:
                await worker.request(request, timeout=TIMEOUT)
            except Exception:                       # busy, crashed: the next edit starts it anyway
                _warmed.pop(key, None)
        asyncio.get_running_loop().create_task(go())
    except Exception:
        _warmed.pop(key, None)


@router.get("/api/builds/{build_id}/editor")
async def editor_get(build_id: str):
    store = get_store()
    key = _key(build_id)
    view = await asyncio.to_thread(_view, store, key)
    warm(store, key)
    return view


async def apply_edits(store, key: str, edits: list, base_revision: int, delta: bool = False) -> dict:
    """Apply a batch under the build's lock (shared by the route and the MCP edit_build tool).

    `delta` answers with the difference (`_delta_view`) when the toolkit reports one; MCP gets the whole view."""
    if _session(store, key) is None:
        not_found("no editor plan for this build")
    async with _lock(key):
        folder, _, _, _ = _paths(store, key)
        folder.mkdir(parents=True, exist_ok=True)
        sandbox.give_to_agent(folder)
        request_path = folder / "request.json"
        request_path.write_text(json.dumps(edits), encoding="utf-8")
        sandbox.give_to_agent(request_path)
        arguments = _arguments(store, key, "apply", base_revision) + ["--edits", str(request_path)]
        report = await _run(store, key, arguments)
        _outcome(report, 0)
        return await _answer(store, key, report, "edit", delta)


async def apply_role_edit(store, key: str, spec: dict) -> dict:
    """"make the roof blue" on the draft: the toolkit resolves the words (roles of the plan, or the selection) into ops and
    applies them as ONE undoable batch, answering with the delta view. Nothing changes when the words match nothing or
    only with low confidence: the answer then has `clarify` (and `applied` False)."""
    if _session(store, key) is None:
        not_found("no editor plan for this build")
    async with _lock(key):
        folder, _, _, _ = _paths(store, key)
        folder.mkdir(parents=True, exist_ok=True)
        sandbox.give_to_agent(folder)
        request_path = folder / "role-edit.json"
        request_path.write_text(json.dumps(spec), encoding="utf-8")
        sandbox.give_to_agent(request_path)
        report = await _run(store, key, _arguments(store, key, "role") + ["--role-edit", str(request_path)])
        _outcome(report, 0)
        if not report.get("applied"):
            return {"applied": False, "clarify": report.get("clarify"), "changes": report.get("changes") or [], "notes": report.get("notes") or []}
        view = await _answer(store, key, report, "edit", True)
        return {"applied": True, "changes": report.get("changes") or [], "notes": report.get("notes") or [],
                "view": view if view.get("delta") else None}


def _touch(store, key: str, kind: str = "edit", view: Optional[dict] = None) -> None:
    workspace.touch_draft(store, key, kind, view if view is not None else _view(store, key))


async def _answer(store, key: str, report: dict, kind: str, delta: bool) -> dict:
    """The response to a committed edit: the difference when asked for and available, else the whole view."""
    small = _delta_view(store, key, report) if delta else None
    if small is not None:
        _touch(store, key, kind, small)         # only the undo depth is read: no need to read the files again
        return small
    view = await asyncio.to_thread(_view, store, key)
    _touch(store, key, kind, view)
    return view


async def replace_plan(store, key: str, mpd: Path, base_revision: Optional[int] = None) -> dict:
    """Swap the whole plan for the model in `mpd` as ONE undoable step (regenerate, accepting a proposal)."""
    if _session(store, key) is None:
        not_found("no editor plan for this build")
    async with _lock(key):
        work = store.work_dir(key)
        work.mkdir(parents=True, exist_ok=True)
        sandbox.give_to_agent(work)
        copy = work / "replace.mpd"
        shutil.copyfile(mpd, copy)
        sandbox.give_to_agent(copy)
        report = await _run(store, key, _arguments(store, key, "replace", base_revision) + ["--from-mpd", str(copy)])
        _outcome(report, 0)
        _touch(store, key)
        return _view(store, key)


def _archive(folder) -> None:
    """Move the session files aside (editor/archive/<time>/) so a new session can start; nothing is deleted."""
    target = folder / "archive" / time.strftime("%Y%m%d-%H%M%S")
    target.mkdir(parents=True, exist_ok=True)
    for name in ("plan.json", "state.json", "preview.mpd", "request.json"):
        if (folder / name).exists():
            shutil.move(str(folder / name), str(target / name))


async def open_session(store, key: str, name: Optional[str] = None, replace: bool = False,
                       mpd: Optional[Path] = None, plan: Optional[dict] = None) -> dict:
    """Start the build's editor session.

    `mpd` is a model file inside the work folder, `plan` a plan (EMPTY_PLAN for a new build); neither gives the toolkit's
    one-brick skeleton."""
    _, plan_path, state_path, _ = _paths(store, key)
    if plan_path.exists() or state_path.exists():
        if not replace:
            raise HTTPException(409, "This build already has an editor plan")
        async with _lock(key):
            _archive(plan_path.parent)
    arguments = _arguments(store, key, "open")
    if plan is not None:
        start = store.work_dir(key) / "start-plan.json"
        start.parent.mkdir(parents=True, exist_ok=True)
        start.write_text(json.dumps(plan), encoding="utf-8")
        sandbox.give_to_agent(start)
        arguments += ["--from", str(start)]
    if mpd is not None:
        arguments += ["--from-mpd", str(mpd)]
    if name is not None:
        arguments += ["--name", name.strip()[:60]]
    async with _lock(key):
        report = await _run(store, key, arguments)
    _outcome(report, 0)
    return _view(store, key)


@router.post("/api/builds/{build_id}/editor/edits")
async def editor_edits(build_id: str, body: EditorEdits):
    """Apply a batch of edit operations; the whole batch is rejected together."""
    store = get_store()
    key = _key(build_id)
    return await apply_edits(store, key, body.edits, body.base_revision, body.delta)


@router.post("/api/builds/{build_id}/editor/undo")
async def editor_undo(build_id: str, body: EditorRevision):
    store = get_store()
    key = _key(build_id)
    if _session(store, key) is None:
        not_found("no editor plan for this build")
    async with _lock(key):
        report = await _run(store, key, _arguments(store, key, "undo", body.base_revision))
        _outcome(report, 0)
        return await _answer(store, key, report, "undo", body.delta)


@router.post("/api/builds/{build_id}/editor/redo")
async def editor_redo(build_id: str, body: EditorRevision):
    store = get_store()
    key = _key(build_id)
    if _session(store, key) is None:
        not_found("no editor plan for this build")
    async with _lock(key):
        report = await _run(store, key, _arguments(store, key, "redo", body.base_revision))
        _outcome(report, 0)
        return await _answer(store, key, report, "redo", body.delta)


async def save_version(store, build_id: str) -> dict:
    """The current preview becomes the build's next version, whatever the session is called."""
    key = _key(build_id)
    session = _session(store, key)
    if session is None:
        not_found("no editor plan for this build")
    _, state, preview = session
    if not sum(row[2] for row in state.get("used") or []):
        raise HTTPException(400, "Add at least one brick before saving a version")
    work = store.work_dir(key)
    target = work / f"{build_id}.mpd"
    async with _lock(key):
        # Snapshot the committed revision; an edit that lands meanwhile saves neither more nor less.
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(preview.encode("utf-8"))
        tmp.replace(target)
        sandbox.give_to_agent(target)
    try:
        ref = await tools.save_version(tools.ToolContext(key, store), str(target), build_id)
    except tools.ToolError as exc:
        raise HTTPException(400, str(exc)) from None
    saved = store.resolve(key, ref["model"])
    _write_build_meta(store, key, saved)      # the session now continues from the saved version
    return {"version": ref["version"], "file": saved.name, "message": f"Saved as v{ref['version']} in My Builds"}


def _build_meta(store, key: str) -> dict:
    try:
        return json.loads((store.chat_dir(key) / "edit.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_build_meta(store, key: str, model: Path) -> None:
    """Remember which model file the session continues from (and its mtime, to notice a changed file)."""
    (store.chat_dir(key) / "edit.json").write_text(
        json.dumps({"file": model.name, "mtime_ns": model.stat().st_mtime_ns}), encoding="utf-8")
