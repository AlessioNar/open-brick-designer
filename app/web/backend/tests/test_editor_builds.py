"""Editing a My Builds model in the 3D editor with no chat: open, edit, save as the next version.

Like test_editor_api, every call goes through the real toolkit CLI in the container.
"""
import os

import pytest
from fastapi.testclient import TestClient

import settings
import tools
from main import app
from store import get_store

TINY = ("0 FILE tiny.ldr\n0 Two bricks\n0 Name: tiny.ldr\n0 Author: Tests\n0 !LDRAW_ORG Model\n"
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n0 STEP\n1 1 0 -24 0 1 0 0 0 1 0 0 0 1 3003.dat\n0 NOFILE\n")


@pytest.fixture(autouse=True)
def traversable_tmp():
    os.chmod(settings.DATA_DIR.parent, 0o755)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def tiny():
    path = settings.GENERATED_DIR / "tiny-build-v1.mpd"
    settings.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(TINY, encoding="utf-8")
    yield path
    for p in settings.GENERATED_DIR.glob("tiny-build-v*"):
        p.unlink()


def test_open_a_build_without_a_chat(client, tiny):
    chats_before = [c["id"] for c in get_store().list_chats()]
    r = client.post("/api/builds/tiny-build/draft/open")
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["build"] == "tiny-build"
    assert [e["ref"] for e in view["plan"]["sections"][0]["steps"][0]] == ["3001.dat"] and view["warnings"] == []
    assert "1 1 0 -24 0" in view["mpd"]
    assert [c["id"] for c in get_store().list_chats()] == chats_before            # no chat appeared
    assert client.get("/api/builds/tiny-build/editor").json()["revision"] == view["revision"]
    assert client.get("/api/builds/ghost/editor").status_code == 404
    # opening it again resumes the session instead of resetting it
    edited = client.post("/api/builds/tiny-build/editor/edits", json={
        "edits": [{"op": "move", "id": "p1", "position": [40, 0, 0]}], "base_revision": view["revision"]})
    assert edited.status_code == 200, edited.text
    again = client.post("/api/builds/tiny-build/draft/open").json()
    assert again["revision"] == edited.json()["revision"] and "1 4 40 0 0" in again["mpd"]


def test_save_is_the_next_version_in_my_builds(client, tiny):
    chats_before = [c["id"] for c in get_store().list_chats()]
    revision = client.post("/api/builds/tiny-build/draft/open").json()["revision"]
    moved = client.post("/api/builds/tiny-build/editor/edits", json={
        "edits": [{"op": "move", "id": "p1", "position": [60, 0, 0]}], "base_revision": revision})
    assert moved.status_code == 200, moved.text
    saved = client.post("/api/builds/tiny-build/draft/save")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["version"] == 2 and body["file"] == "tiny-build-v2.mpd" and body["message"] == "Saved as v2 in My Builds"
    v2 = settings.GENERATED_DIR / "tiny-build-v2.mpd"
    assert "1 4 60 0 0" in v2.read_text() and "1 4 0 0 0" in tiny.read_text()        # the original is kept
    # the save returns after the quick validation; the geometry check and the render (which needs a display; the browser
    # check covers it) finish in the background and leave their result beside the version
    import time as _time
    deadline = _time.monotonic() + 120
    while (tools.read_check(v2) or {}).get("status", "checking") == "checking" and _time.monotonic() < deadline:
        _time.sleep(1)
    assert tools.read_check(v2)["status"] in ("ok", "warnings", "failed")
    listed = {m["file"]: m for m in client.get("/api/models").json()["models"]}
    assert listed["tiny-build-v2.mpd"]["origin"] == "editor" and listed["tiny-build-v1.mpd"]["origin"] is None
    assert [c["id"] for c in get_store().list_chats()] == chats_before
    # the session continues from v2: Edit on v2 resumes, a second save is v3
    assert client.post("/api/builds/tiny-build/draft/open").json()["revision"] == moved.json()["revision"]
    again = client.post("/api/builds/tiny-build/editor/edits", json={
        "edits": [{"op": "move", "id": "p1", "position": [80, 0, 0]}], "base_revision": moved.json()["revision"]})
    assert again.status_code == 200 and client.post("/api/builds/tiny-build/draft/save").json()["version"] == 3
