"""MCP server for coding agents (Claude Code and others) at /mcp, inside the app.

The agent runs outside the app; these tools are its only way in. Off unless LDRAW_NOVA_MCP_TOKEN is set, and every
request needs that token. Edits go through the editor's own path (one undoable step, stale revisions refused), and a
whole model only ever arrives as a proposal the person keeps or discards.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.responses import JSONResponse
from starlette.routing import Route

import editor_tools
import ldraw
import tools
from routers import builds_api, editor, workspace_api
from store import get_store

MAX_ROWS = 200
MAX_MODEL_BYTES = 4 * 1024 * 1024       # the SDK's request limit

INSTRUCTIONS = """Tools for the person's LEGO-compatible builds in Open Brick Designer (LDraw format: 20 units per stud, \
24 per brick, 8 per plate, -Y is up). Call read_build before edit_build. Small changes: edit_build. A new or rebuilt \
model: propose_model; the person then keeps or discards it in the app. Validation does not prove a model can be built."""


def _error(exc: HTTPException) -> ToolError:
    data = editor_tools._error(exc)
    text = data["error"]
    if data.get("conflict"):
        text += f" (the plan is now at revision {data['revision']}: call read_build and redo the edit)"
    return ToolError(text)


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
    rows = [[e["id"], name, editor_tools._part(e), e.get("colour"), e.get("at")]
            for name, e in editor_tools._entries(view["plan"]) if not section or name == section]
    offset = max(offset, 0)
    return {"build": build_id, "revision": view["revision"], "sections": [s.get("name") for s in view["plan"]["sections"]],
            "bounds": editor_tools._bounds(view["plan"]), "warnings": view["warnings"], "parts_total": len(rows),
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


async def propose_model(build_id: str, mpd: str, name: str) -> dict[str, Any]:
    """Offer a complete, self-contained LDraw model (MPD text) for a build. It is validated and then waits as a proposal;
    it never replaces the draft or becomes a version by itself."""
    data = mpd.encode("utf-8")
    if len(data) > MAX_MODEL_BYTES:
        raise ToolError("The model is larger than 4 MB")
    store = get_store()
    try:
        workspace_api._check(store, build_id)
    except HTTPException as exc:
        raise _error(exc) from None
    ctx = tools.ToolContext(chat_id=store.build_key(build_id), store=store, emit=lambda *_: None)
    source = ctx.work_dir / f"mcp-{uuid.uuid4().hex[:12]}.mpd"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(data)
    try:
        result = await tools.publish(ctx, f"output/{source.name}", name, propose_to=build_id)
    except tools.ToolError as exc:
        raise ToolError(str(exc)) from None
    finally:
        source.unlink(missing_ok=True)
    if result.content.startswith("Error:"):
        raise ToolError(result.content[:2000])
    return json.loads(result.content)


TOOLS = (find_parts, list_builds, read_build, edit_build, propose_model)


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
        server.tool()(tool)
    inner = server.streamable_http_app(stateless_http=True, json_response=True)
    async with server.session_manager.run():
        endpoint.inner = inner
        try:
            yield
        finally:
            endpoint.inner = None
