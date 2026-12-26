"""The editor API: edit, undo and redo.

Every route round-trips through the real toolkit CLI (`ldraw-agent editor`),
sandboxed like the agent's own tool calls, so these tests need the container's
baked LDraw library and indexes.
"""
import os

import pytest
from fastapi.testclient import TestClient

import settings
from main import app


@pytest.fixture(autouse=True)
def traversable_tmp():
    """Let the sandboxed toolkit user traverse the redirected /data, like the `ctx` fixture does."""
    os.chmod(settings.DATA_DIR.parent, 0o755)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def apply_edits(client, build, edits, base_revision):
    return client.post(f"/api/builds/{build}/editor/edits",
                       json={"edits": edits, "base_revision": base_revision})


def test_open_edit_undo_redo_and_get(client, build, open_plan):
    opened = open_plan(client, build)
    assert opened["revision"] == 1 and opened["undo_depth"] == 0 and opened["redo_depth"] == 0
    assert opened["plan"]["sections"][0]["steps"][0][0]["id"] == "base"
    assert "0 FILE" in opened["mpd"] and opened["parts"]["rows"] == [{"part": "3005", "colour": 4, "used": 1}]

    moved = apply_edits(client, build, [{"op": "move", "id": "base", "position": [20, -24, 0]}], 1)
    assert moved.status_code == 200, moved.text
    view = moved.json()
    assert view["revision"] == 2 and view["undo_depth"] == 1 and view["redo_depth"] == 0
    assert view["plan"]["sections"][0]["steps"][0][0]["at"] == [20.0, -24.0, 0.0]
    assert "1 4 20 -24 0" in view["mpd"]

    undone = client.post(f"/api/builds/{build}/editor/undo", json={})
    assert undone.status_code == 200
    assert undone.json()["plan"]["sections"][0]["steps"][0][0]["at"] == [0, 0, 0]
    assert undone.json()["undo_depth"] == 0 and undone.json()["redo_depth"] == 1

    redone = client.post(f"/api/builds/{build}/editor/redo", json={})
    assert redone.status_code == 200
    assert redone.json()["plan"]["sections"][0]["steps"][0][0]["at"] == [20.0, -24.0, 0.0]

    assert client.get(f"/api/builds/{build}/editor").json()["revision"] == redone.json()["revision"]


def test_stale_base_revision_is_a_conflict_with_the_current_one(client, build, open_plan):
    open_plan(client, build)
    assert apply_edits(client, build, [{"op": "recolour", "id": "base", "colour": 0}], 1).status_code == 200
    stale = apply_edits(client, build, [{"op": "recolour", "id": "base", "colour": 1}], 1)
    assert stale.status_code == 409
    assert stale.json()["detail"]["revision"] == 2


def test_invalid_edit_rejects_the_whole_batch_and_persists_nothing(client, build, open_plan):
    open_plan(client, build)
    edits = [{"op": "recolour", "id": "base", "colour": 0},
             {"op": "move", "id": "missing", "position": [0, 0, 0]}]
    r = apply_edits(client, build, edits, 1)
    assert r.status_code == 400 and "Unknown entry id missing" in r.text
    view = client.get(f"/api/builds/{build}/editor").json()
    assert view["revision"] == 1 and view["plan"]["sections"][0]["steps"][0][0]["colour"] == 4


def test_failed_rebuild_keeps_the_last_good_plan(client, build, open_plan):
    open_plan(client, build)
    r = apply_edits(client, build, [{"op": "add", "section": "model.ldr", "part": "3005.dat",
                                    "colour": 4, "position": [0, 0, 0]}], 1)
    assert r.status_code == 400 and "same world transform" in r.text
    view = client.get(f"/api/builds/{build}/editor").json()
    assert view["revision"] == 1 and len(view["plan"]["sections"][0]["steps"][0]) == 1
    assert "1 4 0 0 0" in view["mpd"]


SHIP = {"version": 1, "author": "Tests", "sections": [
    {"name": "ship.ldr", "description": "Ship - two wings", "steps": [
        [{"id": "wl", "ref": "wing.ldr", "colour": 15, "at": [-80, 0, 0]},
         {"id": "wr", "ref": "wing.ldr", "colour": 15, "at": [80, 0, 0], "yaw": 180}],
        [{"id": "row", "ref": "3005.dat", "colour": 4, "at": [0, -24, 100], "repeat": {"count": 3, "step": [20, 0, 0]}}]]},
    {"name": "wing.ldr", "description": "wing", "steps": [
        [{"id": "w1", "ref": "3020.dat", "colour": 14, "at": [10, 0, 20]},
         {"id": "w2", "ref": "3020.dat", "colour": 14, "at": [10, 0, 80]}]]}]}


def test_edit_inside_a_sub_model_changes_every_copy(client, build, open_plan):
    open_plan(client, build, SHIP)
    moved = apply_edits(client, build, [{"op": "move", "id": "w1", "section": "wing.ldr", "position": [50, 0, 20]}], 1)
    assert moved.status_code == 200, moved.text
    assert "1 14 50 0 20" in moved.json()["mpd"].split("0 FILE wing.ldr")[1]
    # A repeated run moves by its template, and rotating it is refused with a reason.
    run = apply_edits(client, build, [{"op": "move", "id": "row", "section": "ship.ldr", "position": [20, -24, 100]}], 2)
    assert run.status_code == 200 and "1 4 40 -24 100" in run.json()["mpd"]
    turned = apply_edits(client, build, [{"op": "rotate", "id": "row", "section": "ship.ldr", "axis": "y", "degrees": 90}], 3)
    assert turned.status_code == 400 and "repeated placement" in turned.text
    # The last part of a sub-model can be deleted too: the sub-model section is left with one empty step.
    first = apply_edits(client, build, [{"op": "delete", "id": "w1", "section": "wing.ldr"}], 3)
    assert first.status_code == 200, first.text
    last = apply_edits(client, build, [{"op": "delete", "id": "w2", "section": "wing.ldr"}], 4)
    assert last.status_code == 200 and last.json()["plan"]["sections"][1]["steps"] == [[]]


# --- the resident editor worker ---------------------------------------------------------------------------

def test_cli_arguments_become_a_worker_request():
    from routers import editor as routes
    request = routes._request(["apply", "--plan", "/p", "--state", "/s", "--mpd", "/m", "--base-revision", "3",
                               "--edits", "/e"])
    assert request == {"op": "editor", "action": "apply", "plan": "/p", "state": "/s", "mpd": "/m",
                       "base_revision": 3, "edits": "/e"}
    opened = routes._request(["open", "--plan", "/p", "--state", "/s", "--mpd", "/m", "--from-mpd", "/x", "--name", "n"])
    assert opened["from_mpd"] == "/x" and opened["name"] == "n" and "base_revision" not in opened


def test_edits_run_in_one_resident_process(client, build, open_plan):
    import build_worker
    if "def run_request" not in (settings.TOOLKIT_DIR / "ldraw_tools/commands/editor.py").read_text():
        pytest.skip("this toolkit has no editor worker op")
    build_worker._editor_worker = None
    open_plan(client, build)
    assert apply_edits(client, build, [{"op": "move", "id": "base", "position": [20, -24, 0]}], 1).status_code == 200
    assert client.post(f"/api/builds/{build}/editor/undo", json={}).status_code == 200
    assert client.post(f"/api/builds/{build}/editor/redo", json={}).status_code == 200
    worker = build_worker._editor_worker
    assert worker.alive and worker.starts == 1                           # all four went through the same warm process


def test_a_toolkit_without_the_editor_op_falls_back_to_the_cli(client, build, monkeypatch, open_plan):
    import build_worker

    class OldWorker:
        async def request(self, payload, timeout=None):
            return {"ok": False, "error": f"Unknown op {payload['op']!r}", "error_type": "ValueError"}
    monkeypatch.setattr(build_worker, "get_editor_worker", lambda: OldWorker())
    opened = open_plan(client, build)
    assert opened["revision"] == 1 and "0 FILE" in opened["mpd"]
    assert apply_edits(client, build, [{"op": "recolour", "id": "base", "colour": 0}], 1).status_code == 200


def test_a_worker_that_is_busy_or_crashed_falls_back_to_the_cli(client, build, monkeypatch, open_plan):
    import build_worker

    class BrokenWorker:
        async def request(self, payload, timeout=None):
            raise build_worker.WorkerCrashed("the build worker exited (code 3)")
    monkeypatch.setattr(build_worker, "get_editor_worker", lambda: BrokenWorker())
    assert open_plan(client, build)["revision"] == 1


def test_a_worker_timeout_is_a_gateway_timeout(client, build, monkeypatch, open_plan):
    import build_worker
    open_plan(client, build)

    class SlowWorker:
        async def request(self, payload, timeout=None):
            raise build_worker.WorkerTimeout("the build worker did not answer within 600 s and was stopped")
    monkeypatch.setattr(build_worker, "get_editor_worker", lambda: SlowWorker())
    assert apply_edits(client, build, [{"op": "recolour", "id": "base", "colour": 0}], 1).status_code == 504
