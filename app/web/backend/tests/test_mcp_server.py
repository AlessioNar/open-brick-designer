"""The MCP server at /mcp: off without a token, and find, read, edit and propose on a build with no chat."""
import os

import pytest
from fastapi.testclient import TestClient

import builds
import mcp_server
import settings
import workspace
from main import app
from store import get_store

TOKEN = "test-token"
TINY = ("0 FILE tiny.ldr\n0 Two bricks\n0 Name: tiny.ldr\n0 Author: Tests\n0 !LDRAW_ORG Model\n"
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n0 STEP\n1 1 0 -24 0 1 0 0 0 1 0 0 0 1 3003.dat\n0 NOFILE\n")


@pytest.fixture(scope="module")
def client():
    os.chmod(settings.DATA_DIR.parent, 0o755)
    with TestClient(app, base_url="http://localhost:8765") as c:
        yield c


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("LDRAW_NOVA_MCP_TOKEN", TOKEN)


def rpc(client, method, params=None, token=TOKEN):
    headers = {"Accept": "application/json, text/event-stream", **({"Authorization": f"Bearer {token}"} if token else {})}
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def call(client, tool, /, **arguments):
    answer = rpc(client, "tools/call", {"name": tool, "arguments": arguments})
    assert answer.status_code == 200, answer.text
    result = answer.json()["result"]
    text = result["content"][0]["text"] if result["content"] else ""
    return result.get("isError", False), text if result.get("isError") else result["structuredContent"]


def test_off_without_a_token_and_closed_to_a_wrong_one(client, monkeypatch):
    monkeypatch.delenv("LDRAW_NOVA_MCP_TOKEN", raising=False)
    assert rpc(client, "tools/list").status_code == 404
    monkeypatch.setenv("LDRAW_NOVA_MCP_TOKEN", TOKEN)
    assert rpc(client, "tools/list", token=None).status_code == 401
    assert rpc(client, "tools/list", token="wrong").status_code == 401


def test_lists_only_its_tools(client, token):
    answer = rpc(client, "tools/list")
    assert answer.status_code == 200, answer.text
    assert {t["name"] for t in answer.json()["result"]["tools"]} == {t.__name__ for t in mcp_server.TOOLS}


def test_unknown_build_is_an_error_the_agent_can_read(client, token):
    failed, text = call(client, "read_build", build_id="no-such-build")
    assert failed and "no such build" in text


def test_read_edit_conflict_and_propose(client, token):
    slug, _ = builds.create(get_store(), "mcp build", None)
    settings.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    (settings.GENERATED_DIR / f"{slug}-v1.mpd").write_text(TINY, encoding="utf-8")
    assert slug in {b["id"] for b in call(client, "list_builds")[1]["result"]}
    assert call(client, "find_parts", query="3001")[1]["result"][0]["id"].startswith("3001")

    failed, seen = call(client, "read_build", build_id=slug)
    assert not failed, seen
    assert [row[2] for row in seen["parts"]] == ["3001", "3003"]
    edit = [{"op": "recolour", "id": seen["parts"][0][0], "colour": 14}]
    failed, done = call(client, "edit_build", build_id=slug, edits=edit, base_revision=seen["revision"])
    assert not failed, done
    assert call(client, "read_build", build_id=slug)[1]["parts"][0][3] == 14
    failed, text = call(client, "edit_build", build_id=slug, edits=edit, base_revision=seen["revision"])
    assert failed and str(done["revision"]) in text and "read_build" in text

    chats = [c["id"] for c in get_store().list_chats()]
    failed, offer = call(client, "propose_model", build_id=slug, mpd=TINY, name="offer")
    assert not failed, offer
    stored = workspace.list_proposals(get_store(), slug)
    assert [p["id"] for p in stored] == [offer["proposal"]] and stored[0]["chat_id"] is None
    assert len(builds.versions(slug)) == 1 and [c["id"] for c in get_store().list_chats()] == chats      # no version, no chat
    assert call(client, "read_build", build_id=slug)[1]["revision"] == done["revision"]                  # the draft is untouched
    assert not list((get_store().work_dir(get_store().build_key(slug))).glob("mcp-*.mpd"))
    failed, text = call(client, "propose_model", build_id=slug, mpd="0 nothing", name="empty")
    assert failed and "brick" in text
