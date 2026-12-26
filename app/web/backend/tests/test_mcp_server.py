"""The MCP server at /mcp: off without a token, and find, read, edit and propose on a build with no chat."""
import asyncio
import base64
import os
import re

import pytest
from fastapi.testclient import TestClient

import builds
import collection_store
import mcp_server
import tools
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


# --- building from nothing ---------------------------------------------------------------------------------------------

def content(client, tool, /, **arguments):
    result = rpc(client, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]
    assert not result.get("isError"), result
    return result["content"]


def proposals(slug):
    return [p["id"] for p in workspace.list_proposals(get_store(), slug)]


def leftovers(slug):
    return list(get_store().work_dir(get_store().build_key(slug)).glob("mcp-*"))


def test_script_check_render_and_propose_by_path(client, token):
    slug = call(client, "create_build", title="From a script")[1]["id"]
    out = content(client, "run_script", build_id=slug, code=(
        "import ldraw_tools\nfrom pathlib import Path\n"
        f"Path('output/model.mpd').write_text({TINY!r})\nprint('written')"))[0]["text"]
    assert "exit code 0" in out and "written" in out
    failed, checked = call(client, "check_model", build_id=slug, path="output/model.mpd")
    assert not failed and isinstance(checked["checks_passed"], bool) and checked["report"]
    images = content(client, "render_model", build_id=slug, path="output/model.mpd", views=["home", "top"])
    assert [(i["type"], i["mimeType"]) for i in images] == [("image", "image/png")] * 2
    assert all(base64.b64decode(i["data"]).startswith(b"\x89PNG") for i in images)
    failed, offer = call(client, "propose_model", build_id=slug, name="scripted", path="output/model.mpd")
    assert not failed and proposals(slug) == [offer["proposal"]] and not builds.versions(slug)
    assert not leftovers(slug)


def test_generator_result_is_a_proposal(client, token):
    listed = call(client, "list_generators")[1]["generators"]
    assert "tree" in {g["id"] for g in listed} and "params" not in listed[0]
    assert not any(g["id"].startswith("template:") for g in listed)
    assert [g["id"] for g in call(client, "list_generators", query="GARDEN lantern")[1]["generators"]] == ["street-lantern"]
    assert call(client, "list_generators", generator="tree")[1]["defaults"]
    slug = call(client, "create_build", title="A tree")[1]["id"]
    failed, offer = call(client, "run_generator", build_id=slug, generator="tree", params={})
    assert not failed, offer
    assert offer["params"] and proposals(slug) == [offer["proposal"]] and not builds.versions(slug) and not leftovers(slug)
    failed, _ = call(client, "run_generator", build_id=slug, generator="no-such-generator", params={})
    assert failed


@pytest.mark.parametrize("path", ["../../secret.mpd", "/config/models.mpd", "/opt/ldraw-nova/examples/bridge.mpd", "output/none.mpd"])
def test_models_outside_the_build_folder_are_refused(client, token, path):
    slug = call(client, "create_build", title="Paths")[1]["id"]
    for tool, more in (("check_model", {}), ("render_model", {}), ("propose_model", {"name": "x"})):
        assert call(client, tool, build_id=slug, path=path, **more)[0], (tool, path)
    assert not proposals(slug)


def test_bad_arguments(client, token):
    slug = call(client, "create_build", title="Arguments")[1]["id"]
    assert call(client, "propose_model", build_id=slug, name="x")[0]
    assert call(client, "propose_model", build_id=slug, name="x", path="output/a.mpd", mpd=TINY)[0]
    assert call(client, "render_model", build_id=slug, path="output/a.mpd", views=["--help"])[0]
    assert call(client, "create_build", title="  ")[0]
    assert call(client, "run_script", build_id="no-such-build", code="print(1)")[0]


def test_my_parts(client, token, monkeypatch):
    monkeypatch.setattr(collection_store, "source_ids", lambda: [])
    assert "no parts lists" in call(client, "my_parts")[1]
    monkeypatch.undo()
    monkeypatch.setenv("LDRAW_NOVA_MCP_TOKEN", TOKEN)
    made = client.post("/api/inventories", json={"name": "MCP parts", "csv": "Part,Color,Quantity\n3001,4,7\n"})
    assert made.status_code == 200, made.text
    try:
        failed, owned = call(client, "my_parts", query="3001")
        assert not failed and [(m["part"], m["colour"], m["qty"]) for m in owned["matches"]] == [("3001", 4, 7)]
        assert not any("mcp" in b["id"] and "parts" in b["id"] for b in call(client, "list_builds")[1]["result"])
    finally:         # later tests count what is owned
        assert client.delete(f"/api/inventories/{made.json()['inventory']['id']}").status_code == 200


def test_my_parts_leaves_built_sets_alone_and_knows_places(client, token):
    ids = []
    try:
        for name, qty in (("Here parts", 7), ("There parts", 5)):
            made = client.post("/api/inventories", json={"name": name, "csv": f"Part,Color,Quantity\n3001,4,{qty}\n"})
            ids.append(made.json()["inventory"]["id"])
        assert client.patch(f"/api/inventories/{ids[1]}", json={"place": " Rome "}).json()["inventory"]["place"] == "Rome"
        assert client.patch(f"/api/inventories/{ids[1]}", json={}).status_code == 422
        built = collection_store.load_copy(ids[0])
        built |= {"kind": "set", "set": {"set_num": "1-1", "name": "Built", "state": "built", "copies": 1}}
        collection_store.save(built)

        def owned(**args):
            failed, got = call(client, "my_parts", query="3001", **args)
            return got if failed else sum(m["qty"] for m in got["matches"])
        assert owned() == 5 and owned(include_built=True) == 12
        assert owned(place="rome") == 5 and "Places: Rome" in owned(place="Paris")
        found = call(client, "my_parts")[1]
        assert found["built_sets_left_out"] == ["Here parts"] and [i["place"] for i in found["inventories"]] == ["Rome"]
        assert client.patch(f"/api/inventories/{ids[1]}", json={"place": ""}).json()["inventory"]["place"] == ""
    finally:
        for source in ids:
            client.delete(f"/api/inventories/{source}")


def test_a_slow_call_goes_on_and_is_picked_up_once(client, token, monkeypatch):
    slug = call(client, "create_build", title="Slow")[1]["id"]
    monkeypatch.setattr(mcp_server, "WAIT_SECONDS", 0.2)

    async def slow(*_args, **_kwargs):
        await asyncio.sleep(0.6)
        return tools.ToolResult("[exit code 0]\ndone")
    monkeypatch.setattr(tools, "t_run_python", slow)
    note = content(client, "run_script", build_id=slug, code="")[0]["text"]
    job = re.search(r'job "(\w+)"', note).group(1)
    for _ in range(20):
        text = content(client, "wait_for", job=job)[0]["text"]
        if "Still running" not in text:
            break
    assert "done" in text
    failed = rpc(client, "tools/call", {"name": "wait_for", "arguments": {"job": job}}).json()["result"]
    assert failed["isError"] and "No such job" in failed["content"][0]["text"]


def test_report_names_parts_and_lists_a_problem_once():
    problem = {"code": "assembly.floating_group", "instances": [1]}
    report = mcp_server._report({"diagnostics": [problem], "geometry": {
        "diagnostics": [dict(problem)], "instances": [{"index": 1, "part": "3001.dat", "position": [0.0, -24.0, 10.0]}], "contact_count": 3}})
    assert report == {"diagnostics": [{**problem, "parts": ["3001.dat at [0, -24, 10]"]}], "geometry": {"contact_count": 3}}
