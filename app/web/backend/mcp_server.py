"""MCP server for coding agents (Claude Code and others) at /mcp, inside the app.

The agent runs outside the app; these tools are its only way in. Off unless LDRAW_NOVA_MCP_TOKEN is set, and every
request needs that token. Edits go through the editor's own path (one undoable step, stale revisions refused), and a
whole model only ever arrives as a proposal the person keeps or discards. Scripts run in the app's sandbox, never as the
server. Models, scripts and images live in the build's own work folder ("output/..."), so a big model does not have to
travel through the agent: a script writes it and check_model, render_model and propose_model take its path.
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import os
import shutil
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from starlette.responses import JSONResponse
from starlette.routing import Route

import builds
import collection_store
import inventories
import ldraw
import parts_steering
import sandbox
import tools
from routers import builds_api, editor, workspace_api
from store import get_store

MAX_ROWS = 200
MAX_PARTS = 50
MAX_MODEL_BYTES = 4 * 1024 * 1024       # the SDK's request limit
MAX_ITEMS = 40                          # longest list kept in a check report
SCRIPT_SECONDS = 900
WAIT_SECONDS = 45                       # Claude Code gives up on a call after 60 s; slower work goes on, see wait_for
VIEWS = ("home", "front", "back", "left", "right", "top", "bottom")

INSTRUCTIONS = """Tools for the person's LEGO-compatible builds in Open Brick Designer (LDraw format: 20 units per stud, \
24 per brick, 8 per plate, -Y is up).
Small change to a build: read_build, then edit_build.
House, car or other common subject: list_generators, then run_generator.
Your own design: create_build if needed, run_script to write an .mpd under output/, check_model, render_model and look at \
the images, repair, then propose_model with its path. The person keeps or discards the proposal in the app.
Building from the person's own bricks: my_parts first. Use only free parts, never those of a built set unless told to.
A slow call answers with a job id instead of its result: call wait_for with it.
Passing the checks does not prove that a model can be built."""


def _error(exc: HTTPException) -> ToolError:
    detail = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
    text = str(detail.get("detail"))[:300]
    if "revision" in detail:
        text += f" (the plan is now at revision {detail['revision']}: call read_build and redo the edit)"
    return ToolError(text)


def _bounds(plan: dict) -> dict:
    """Box around the placed parts' origins (not their full geometry)."""
    points = [e["at"] for _, e in _entries(plan) if isinstance(e.get("at"), list) and len(e["at"]) == 3]
    return {name: [pick(p[i] for p in points) for i in range(3)] for name, pick in (("min", min), ("max", max))} if points else {}


def _entries(plan: dict):
    for section in plan.get("sections", []):
        for step in section.get("steps", []):
            for entry in step:
                if isinstance(entry, dict) and entry.get("id"):
                    yield section.get("name"), entry


async def find_parts(query: str, limit: int = 20) -> list[dict]:
    """Search the LDraw parts library by number or words of the description, e.g. "plate 2 x 4"."""
    return ldraw.find_parts(query[:200], max(1, min(limit, 60)))


async def list_builds() -> list[dict]:
    """The person's builds, newest first: the ids the other tools take."""
    items = await asyncio.to_thread(builds_api._build_items)
    return [{"id": b["id"], "title": b["title"], "versions": b["versions"]} for b in items]


async def read_build(build_id: str, section: str = "", offset: int = 0) -> dict[str, Any]:
    """A build's current draft: its revision and its parts as [id, section, part, colour, position]. Opens a draft on
    the latest version when there is none. Up to 200 parts a call; page with offset."""
    store = get_store()
    try:
        await workspace_api._ensure_draft(store, build_id)
        view = editor._view(store, store.build_key(build_id))
    except HTTPException as exc:
        raise _error(exc) from None
    rows = [[e["id"], name, str(e.get("ref") or "").removesuffix(".dat"), e.get("colour"), e.get("at")]
            for name, e in _entries(view["plan"]) if not section or name == section]
    offset = max(offset, 0)
    return {"build": build_id, "revision": view["revision"], "sections": [s.get("name") for s in view["plan"]["sections"]],
            "bounds": _bounds(view["plan"]), "warnings": view["warnings"], "parts_total": len(rows),
            "parts": rows[offset:offset + MAX_ROWS]}


async def edit_build(build_id: str, edits: list[dict], base_revision: int) -> dict[str, Any]:
    """Change the draft in one undoable batch, all or nothing, at most 100 operations. Each edit has "op" and:
    add: section, part, colour, position [x, y, z]; move: id, position; rotate: id, axis, degrees; recolour: id, colour;
    delete: id; snap: id, to. base_revision comes from read_build."""
    if not 1 <= len(edits) <= editor.MAX_EDITS:
        raise ToolError(f"edits must hold 1 to {editor.MAX_EDITS} operations")
    store = get_store()
    try:
        workspace_api._check(store, build_id)
        view = await editor.apply_edits(store, store.build_key(build_id), edits, base_revision)
    except HTTPException as exc:
        raise _error(exc) from None
    return {"revision": view["revision"], "applied": len(edits), "warnings": view["warnings"]}


def _context(build_id: str) -> tools.ToolContext:
    """The build's work folder."""
    store = get_store()
    try:
        workspace_api._check(store, build_id)
    except HTTPException as exc:
        raise _error(exc) from None
    ctx = tools.ToolContext(store.build_key(build_id), store)
    ctx.work_dir.mkdir(parents=True, exist_ok=True)
    sandbox.give_to_agent(ctx.work_dir)
    return ctx


def _model(ctx: tools.ToolContext, path: str):
    try:
        found = tools.resolve_path(ctx, path)
    except tools.ToolError as exc:
        raise ToolError(str(exc)) from None
    if not found.is_file() or found.suffix.lower() not in (".mpd", ".ldr"):
        raise ToolError(f"There is no .mpd or .ldr model at {path}")
    return found


async def _propose(ctx: tools.ToolContext, path: str) -> dict[str, Any]:
    try:
        return await tools.propose(ctx, path)
    except tools.ToolError as exc:
        raise ToolError(str(exc)) from None


async def propose_model(build_id: str, path: str = "", mpd: str = "") -> dict[str, Any]:
    """Offer a complete, self-contained LDraw model for a build: the path of a file a script wrote (output/model.mpd), or
    its text in mpd. It is validated and then waits as a proposal; it never replaces the draft or becomes a version by
    itself."""
    if bool(path) == bool(mpd):
        raise ToolError("Give either path or mpd")
    ctx = _context(build_id)
    if path:
        _model(ctx, path)
        return await _propose(ctx, path)
    data = mpd.encode("utf-8")
    if len(data) > MAX_MODEL_BYTES:
        raise ToolError("The model is larger than 4 MB")
    source = ctx.work_dir / f"mcp-{uuid.uuid4().hex[:12]}.mpd"
    source.write_bytes(data)
    try:
        return await _propose(ctx, f"output/{source.name}")
    finally:
        source.unlink(missing_ok=True)


async def create_build(title: str) -> dict[str, str]:
    """Start a new, empty build in My Builds and return its id."""
    title = " ".join(title.split())[:120]
    if not title:
        raise ToolError("The title cannot be empty")
    slug, _record = await asyncio.to_thread(builds.create, get_store(), title)
    return {"id": slug}


async def list_generators(generator: str = "", query: str = "") -> dict[str, Any]:
    """The generators, which make a complete valid model from a few settings. Without arguments: the built-in ones. With
    query: also the templates made from existing models, matched by words such as "truck". With generator (an id): its
    full settings schema and defaults."""
    try:
        entries = (await builds_api.generators_list())["generators"]
    except HTTPException as exc:
        raise _error(exc) from None
    if generator:
        found = next((e for e in entries if e["id"] == generator), None)
        if found is None:
            raise ToolError(f"No generator {generator!r}; call list_generators without an argument for the ids")
        return found
    rows = [{k: e.get(k) for k in ("id", "title", "families", "description")} for e in entries]
    words = query.lower().split()
    if words:
        rows = [r for r in rows if all(w in json.dumps(r, ensure_ascii=False).lower() for w in words)]
        return {"generators": rows[:MAX_ITEMS], "more": max(0, len(rows) - MAX_ITEMS)}
    built_in = [r for r in rows if not r["id"].startswith("template:")]
    return {"generators": built_in, "templates_not_listed": len(rows) - len(built_in)}


async def run_generator(build_id: str, generator: str, params: dict[str, Any]) -> dict[str, Any]:
    """Build a model with a generator and leave it as a proposal in the build. Settings out of range are adjusted; the
    notes say how."""
    ctx = _context(build_id)
    folder = ctx.work_dir / f"mcp-{uuid.uuid4().hex[:12]}"
    folder.mkdir()
    sandbox.give_to_agent(folder)
    try:
        reply = await builds_api._worker({"op": "build", "outdir": str(folder), "generator": generator, "params": params,
                                          "name": "model", "geometry": False, "glb": False})
        if not reply.get("ok") or "mpd" not in reply.get("paths", {}):
            raise ToolError(builds_api._first_error(reply))
        made = reply["generator"]
        offer = await _propose(ctx, f"output/{folder.name}/model.mpd")
        return {**offer, "params": made["params"], "notes": made.get("notes", [])}
    except HTTPException as exc:
        raise _error(exc) from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def my_parts(query: str = "", colour: int | None = None, limit: int = 40, place: str = "",
                   include_built: bool = False) -> dict[str, Any]:
    """The bricks the person has free to build with: part number, LDraw colour code, quantity, description.
    query: words of the description or a part number; empty lists the most owned. The answer names the lists counted (id,
    place). Parts of built sets and models are left out; include_built counts them too: only when the person says that a set
    may be taken apart. place: count only the lists kept there; parts in different places are hard to bring together, so
    when the lists span several, ask which to use. To check a finished model, in run_script: ./ldraw-agent inventory check
    output/model.mpd ID,ID --mode only --available"""
    store = get_store()
    lists = await asyncio.to_thread(inventories.list_inventories)
    if not lists:
        raise ToolError("The person has no parts lists in My Parts")
    places = sorted({i["place"] for i in lists if i["place"]})
    if place.strip():
        lists = [i for i in lists if i["place"].casefold() == place.strip().casefold()]
        if not lists:
            raise ToolError(f"No parts list is kept in {place.strip()!r}. Places: {', '.join(places) or 'none set'}")
    built = [i for i in lists if (i.get("set") or {}).get("state") == "built"]
    if not include_built:
        lists = [i for i in lists if i not in built]
        if not lists:
            raise ToolError("Every list here is a built set, so no part is free. Ask before taking a set apart")
    ids = [i["id"] for i in lists]
    # An id no build can have (slugs never hold "--"), so its work folder never shows in My Builds.
    ctx = tools.ToolContext(store.build_key("mcp--parts"), store)
    limit = max(1, min(limit, MAX_PARTS))
    argv = ["./ldraw-agent", "inventory", "search", ",".join(ids), "--limit", str(limit + 1), "--json", *collection_store.cli_store_args(),
            *(["--colour", str(colour)] if colour is not None else []), *([] if include_built else ["--available"])]
    if query.strip():
        argv += ["--", query.strip()[:200]]               # after --: a query starting with "-" is not an option
    run = await tools.run_command(ctx, argv, 120)
    try:
        data = json.loads(run.stdout)
        matches = data["matches"]
    except (ValueError, KeyError, TypeError):
        raise ToolError("The parts search failed. " + run.as_text()[-500:]) from None
    rows = [{"part": str(m["part"]), "colour": int(m["colour"]), "colour_name": parts_steering.safe_name(m.get("colour_name")),
             "qty": int(m["qty"]), "description": parts_steering.safe_name(m["description"], 80) if m.get("description") else ""}
            for m in matches[:limit]]
    found = {"inventories": [{"id": i["id"], "name": i["name"], "place": i["place"]} for i in lists], "count": len(rows),
             "more": len(matches) > limit, "matches": rows}
    if built and not include_built:
        found["built_sets_left_out"] = [i["name"] for i in built]
    return found


async def run_script(build_id: str, code: str, timeout: int = 120) -> str:
    """Run a Python script in the app's sandbox, in the LDraw toolkit's folder. Write every file under output/ (kept with
    the build); everything else is read-only. ldraw_tools can be imported, and subprocess can run ./ldraw-agent (start
    with: ./ldraw-agent --help) for discovery, plans, builds and snapping. instructions.md and docs/agent/ hold the
    guides. Returns the exit code and output, cut at 20,000 characters. timeout: seconds, at most 900."""
    ctx = _context(build_id)
    return await tools.run_python(ctx, code, max(1, min(timeout, SCRIPT_SECONDS)))


def _report(data: dict) -> dict:
    """A validation report for an agent: each problem once, naming its parts; no lists of every part and contact."""
    geometry = data.get("geometry") or {}
    where = {i["index"]: f"{i['part']} at {[round(v) for v in i['position']]}" for i in geometry.get("instances", [])}
    for problem in data.get("diagnostics", []):
        if problem.get("instances"):
            problem["parts"] = [where.get(i, str(i)) for i in problem["instances"]]
    for key in ("diagnostics", "instances", "contacts", "overlaps", "confirmed_components", "optimistic_components"):
        geometry.pop(key, None)
    return _shorten(data)


def _shorten(value):
    """Cut the long lists of a report, saying how many entries were left out."""
    if isinstance(value, dict):
        return {k: _shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        kept = [_shorten(v) for v in value[:MAX_ITEMS]]
        return kept if len(value) <= MAX_ITEMS else [*kept, f"({len(value) - MAX_ITEMS} more)"]
    return value


async def check_model(build_id: str, path: str) -> dict[str, Any]:
    """Validate a model under output/: syntax, structure, overlaps, connections and appearance. Can take minutes for a
    model of thousands of parts."""
    ctx = _context(build_id)
    model = _model(ctx, path)
    report = ctx.work_dir / f"mcp-{uuid.uuid4().hex[:12]}.json"
    try:
        run = await tools.run_command(ctx, ["./ldraw-agent", "validate", str(model), "--geometry", "--limit", "100000",
                                            "--report", str(report)], SCRIPT_SECONDS)
        if run.exit_code not in (0, 1) or not report.is_file():
            raise ToolError("The check could not finish. " + run.as_text()[-1500:])
        return {"checks_passed": run.exit_code == 0, "report": _report(json.loads(report.read_text(encoding="utf-8")))}
    finally:
        report.unlink(missing_ok=True)


async def render_model(build_id: str, path: str, views: list[str] | None = None) -> list[Image]:
    """Pictures of a model under output/, to look at before proposing it. views: up to 4 of home, front, back, left,
    right, top, bottom; default home and front."""
    views = list(dict.fromkeys(views or ["home", "front"]))
    if len(views) > 4 or not set(views) <= set(VIEWS):
        raise ToolError(f"views: up to 4 of {', '.join(VIEWS)}")
    ctx = _context(build_id)
    model = _model(ctx, path)
    folder = ctx.work_dir / f"mcp-{uuid.uuid4().hex[:12]}"
    folder.mkdir()
    sandbox.give_to_agent(folder)
    try:
        run = await tools.run_command(ctx, ["./ldraw-agent", "render", str(model), "--outdir", str(folder), "--views", *views], 600)
        pictures = [folder / f"{view}.png" for view in views]
        if run.exit_code != 0 or not all(p.is_file() for p in pictures):
            raise ToolError("Rendering failed. " + run.as_text()[-1500:])
        return [Image(data=p.read_bytes(), format="png") for p in pictures]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


_jobs: dict[str, asyncio.Task] = {}      # ponytail: in memory; a restart of the app forgets them


async def _answer(job: str):
    """The job's result, or None when it is still running after WAIT_SECONDS. A delivered job is forgotten."""
    task = _jobs[job]
    await asyncio.wait({task}, timeout=WAIT_SECONDS)
    if not task.done():
        return None
    _jobs.pop(job, None)
    return task.result()


def _patient(tool):
    """The tool, answering with a job id when it takes longer than the client waits."""
    shape = tool.__annotations__["return"]

    @functools.wraps(tool)
    async def run(*args, **kwargs):
        job = uuid.uuid4().hex[:12]
        _jobs[job] = asyncio.create_task(tool(*args, **kwargs))
        result = await _answer(job)
        if result is not None:
            return result
        note = f'Still running. Call wait_for with job "{job}" for the result.'
        return {"job": job, "note": note} if shape.startswith("dict") else [note] if shape.startswith("list") else note
    return run


async def wait_for(job: str) -> Any:
    """The result of a slow call that answered with a job id. Waits up to 45 seconds; call it again while still running."""
    if job not in _jobs:
        raise ToolError("No such job: its result was already given, or the app restarted")
    result = await _answer(job)
    return result if result is not None else f'Still running. Call wait_for with job "{job}" again.'


TOOLS = (find_parts, my_parts, list_builds, create_build, read_build, edit_build, list_generators, wait_for,
         *map(_patient, (run_generator, run_script, check_model, render_model, propose_model)))


class Endpoint:
    """The /mcp route: 404 while no token is configured, 401 without it, else the MCP app of the running server."""

    inner = None

    async def __call__(self, scope, receive, send):
        token = os.environ.get("LDRAW_NOVA_MCP_TOKEN", "").strip()
        given = dict(scope["headers"]).get(b"authorization", b"")
        if not token or self.inner is None:
            response = JSONResponse({"detail": "The MCP server is off: set LDRAW_NOVA_MCP_TOKEN"}, status_code=404)
        elif not hmac.compare_digest(given, b"Bearer " + token.encode()):
            response = JSONResponse({"detail": "Missing or wrong MCP token"}, status_code=401)
        else:
            return await self.inner(scope, receive, send)
        await response(scope, receive, send)


endpoint = Endpoint()
route = Route("/mcp", endpoint=endpoint)


@asynccontextmanager
async def running():
    """Run the server for the app's lifetime (a session manager runs once, so each start gets a new one)."""
    server = MCPServer("open-brick-designer", instructions=INSTRUCTIONS)
    for tool in TOOLS:
        server.tool(structured_output=False if tool is wait_for else None)(tool)      # wait_for may return pictures
    inner = server.streamable_http_app(stateless_http=True, json_response=True)
    async with server.session_manager.run():
        endpoint.inner = inner
        try:
            yield
        finally:
            endpoint.inner = None
            for task in _jobs.values():
                task.cancel()
            _jobs.clear()
