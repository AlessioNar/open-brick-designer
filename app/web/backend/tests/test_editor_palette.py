"""The editor palette: the colour table, the part search and what is left of the person's parts."""
import json
import os

import pytest
from fastapi.testclient import TestClient

import settings
from main import app


@pytest.fixture(autouse=True)
def traversable_tmp():
    os.chmod(settings.DATA_DIR.parent, 0o755)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def inventories_dir(tmp_path, monkeypatch):
    path = tmp_path / "inventories"
    path.mkdir()
    monkeypatch.setattr(settings, "INVENTORIES_DIR", path)
    for folder in (path, *path.parents[:3]):      # the sandboxed toolkit user must be able to read it
        os.chmod(folder, 0o755)
    return path


def test_every_colour_offered_is_in_the_table(client):
    colours = client.get("/api/editor/colours").json()["colours"]
    assert colours and {c["code"] for c in colours} >= {0, 1, 4, 15}
    assert not {16, 24} & {c["code"] for c in colours}
    assert all(c["name"] and len(c["hex"]) == 7 and c["hex"][0] == "#" for c in colours)
    assert len({c["code"] for c in colours}) == len(colours)


@pytest.mark.files_only
def test_library_search_without_parts_lists(client, build, inventories_dir):
    url = f"/api/builds/{build}/editor/palette"
    body = client.get(url + "?query=3005").json()
    assert body["mode"] == "off" and body["items"]
    first = body["items"][0]
    assert first["part"] == "3005" and first["description"] and first["owned_total"] is None
    assert client.get(url).json()["items"] == []
    assert client.get(url + "?inventory_only=true").status_code == 400
    assert client.get(url + "?query=brick&colour=24").status_code == 400
    assert client.get("/api/builds/nope/editor/palette?query=brick").status_code == 404


@pytest.mark.files_only
def test_available_is_owned_minus_used_and_returns_on_delete(client, build, inventories_dir, open_plan):
    (inventories_dir / "bricks.json").write_text(json.dumps({"id": "bricks", "name": "bricks", "rows": [{"part": "3005", "colour": 4, "qty": 2}]}))
    view = open_plan(client, build)                                          # the skeleton is one 3005 in colour 4

    def row():
        r = client.get(f"/api/builds/{build}/editor/palette?query=3005&inventory_only=true")
        assert r.status_code == 200, r.text
        item = next(i for i in r.json()["items"] if i["part"] == "3005")
        colour = item["colours"][0]
        return colour["owned"], colour["used"], colour["available"], item["used_up"]

    def edit(view, *edits):
        r = client.post(f"/api/builds/{build}/editor/edits", json={"edits": edits, "base_revision": view["revision"]})
        assert r.status_code == 200, r.text
        return r.json()
    assert row() == (2, 1, 1, False)
    placed = edit(view, {"op": "add", "section": "model.ldr", "part": "3005.dat", "colour": 4, "position": [0, -24, 0]})
    assert row() == (2, 2, 0, True)
    edit(placed, {"op": "delete", "id": "e1"})
    assert row() == (2, 1, 1, False)
