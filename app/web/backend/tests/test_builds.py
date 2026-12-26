"""Builds: the entity (create, list, detail, rename), generating versions with their settings, import, and models that predate builds showing up as builds. The generate and publish parts run the real toolkit
like the other editor tests, so they need the container."""
import os

import pytest
from fastapi.testclient import TestClient

import builds
import settings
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
def legacy():
    """A model from before builds: a file in data/generated, produced by a chat, with no build folder."""
    settings.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    paths = []
    for n in (1, 2):
        path = settings.GENERATED_DIR / f"old-barn-v{n}.mpd"
        path.write_text(TINY.replace("Two bricks", f"Old barn {n}"), encoding="utf-8")
        paths.append(path)
    store = get_store()
    chat = store.create_chat(title="Make a barn")
    for path in paths:
        store.add_model(chat["id"], "Old barn", path, [])
    lonely = store.create_chat(title="Just talking")
    yield {"paths": paths, "chat": chat["id"], "lonely": lonely["id"]}
    for path in settings.GENERATED_DIR.glob("old-barn*"):
        path.unlink()


def test_create_list_detail_rename(client):
    created = client.post("/api/builds", json={"title": "My Red Car", "source": {"kind": "generator"}})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["id"] == "my-red-car" and body["build"]["key"] == "b-my-red-car"
    assert body["versions"] == [] and body["build"]["versions"] == 0 and body["source"]["kind"] == "generator"
    stored = builds.read(get_store(), "my-red-car")
    assert stored["id"] == "b-my-red-car" and stored["title"] == "My Red Car" and stored["chats"] == []
    again = client.post("/api/builds", json={"title": "My Red Car"}).json()
    assert again["id"] == "my-red-car-2"                       # the same title never reuses a build
    assert client.post("/api/builds", json={}).json()["build"]["title"] == "Untitled build"
    listed = {b["id"]: b for b in client.get("/api/builds").json()["builds"]}
    assert listed["my-red-car"]["title"] == "My Red Car" and listed["my-red-car"]["latest"] is None
    assert client.get("/api/builds/my-red-car").json()["build"]["title"] == "My Red Car"
    renamed = client.patch("/api/builds/my-red-car", json={"title": "Fast car"})
    assert renamed.status_code == 200 and renamed.json()["build"]["title"] == "Fast car"
    assert client.get("/api/builds/my-red-car").json()["build"]["title"] == "Fast car"
    assert client.patch("/api/builds/my-red-car", json={"title": "   "}).status_code == 422
    assert client.get("/api/builds/ghost").status_code == 404
    assert client.get("/api/builds/..%2Fetc").status_code == 404


def test_import_a_model_file_makes_versions(client):
    slug = client.post("/api/builds", json={"title": "Imported tiny", "source": {"kind": "import"}}).json()["id"]
    assert client.post(f"/api/builds/{slug}/import", json={"filename": "x.txt", "content": TINY}).status_code == 422
    assert client.post(f"/api/builds/{slug}/import", json={"filename": "x.ldr", "content": "0 nothing here\n"}).status_code == 422
    first = client.post(f"/api/builds/{slug}/import", json={"filename": "tiny.ldr", "content": TINY})
    assert first.status_code == 200 and first.json() == {"version": 1, "file": f"{slug}-v1.ldr"}
    assert client.post(f"/api/builds/{slug}/import", json={"filename": "again.mpd", "content": TINY}).json()["version"] == 2
    detail = client.get(f"/api/builds/{slug}").json()
    assert [(v["version"], v["origin"]) for v in detail["versions"]] == [(1, "import"), (2, "import")]
    assert detail["build"]["latest"]["version"] == 2 and detail["build"]["source"]["filename"] == "again.mpd"
    listed = {b["id"]: b for b in client.get("/api/builds").json()["builds"]}
    assert listed[slug]["latest_origin"] == "import"
    for path in settings.GENERATED_DIR.glob(f"{slug}-v*"):
        path.unlink()


def test_legacy_models_are_builds_and_nothing_is_lost(client, legacy):
    before = sorted(p.read_text() for p in legacy["paths"])
    listed = {b["id"]: b for b in client.get("/api/builds").json()["builds"]}
    barn = listed["old-barn"]
    assert barn["versions"] == 2 and barn["latest"]["version"] == 2 and barn["title"] == "Old barn 2"
    assert barn["source"]["kind"] == "ai"
    assert not (get_store().builds_dir / "old-barn" / "build.json").exists()          # listing writes nothing
    detail = client.get("/api/builds/old-barn").json()
    assert [(v["version"], v["origin"]) for v in detail["versions"]] == [(1, "ai"), (2, "ai")]
    # the first action stores the record; the files and the chat are untouched
    assert client.patch("/api/builds/old-barn", json={"title": "Barn"}).status_code == 200
    stored = builds.read(get_store(), "old-barn")
    assert stored["title"] == "Barn" and stored["chats"] == [legacy["chat"]]
    assert sorted(p.read_text() for p in legacy["paths"]) == before
    assert get_store().get_chat(legacy["chat"])["title"] == "Make a barn"
    assert len(get_store().models(legacy["chat"])) == 2
    assert {m["file"] for m in client.get("/api/models").json()["models"]} >= {"old-barn-v1.mpd", "old-barn-v2.mpd"}


def test_a_model_dropped_into_the_folder_is_a_build_too(client):
    path = settings.GENERATED_DIR / "dropped-in.mpd"
    path.write_text(TINY)
    try:
        detail = client.get("/api/builds/dropped-in").json()
        assert [(v["version"], v["file"], v["origin"]) for v in detail["versions"]] == [(1, "dropped-in.mpd", "import")]
        assert builds.next_version("dropped-in") == 2
    finally:
        path.unlink()


def test_settings_make_a_version_and_are_remembered(client):
    generators = client.get("/api/generators").json()
    house = next(g for g in generators["generators"] if g["id"] == "house")
    assert house["params"]["properties"]["width"]["maximum"] == 24 and "tan" in {c["name"] for c in generators["colours"]}
    slug = client.post("/api/builds", json={"title": "Test house", "source": {"kind": "generator"}}).json()["id"]

    def make(**params):
        return client.post(f"/api/builds/{slug}/draft/regenerate", json={"generator": "house", "params": params})
    for number, params in enumerate(({"width": 8, "roof_colour": "blue"}, {"width": 10, "windows": 4}), 1):
        made = make(**params)
        assert made.status_code == 200, made.text
        saved = client.post(f"/api/builds/{slug}/draft/save")
        assert saved.status_code == 200, saved.text
        assert saved.json()["file"] == f"{slug}-v{number}.mpd" and (settings.GENERATED_DIR / f"{slug}-v{number}.mpd").is_file()
    detail = client.get(f"/api/builds/{slug}").json()
    assert [v["version"] for v in detail["versions"]] == [1, 2]
    assert detail["source"]["generator"] == "house" and detail["source"]["params"]["width"] == 10      # the form reopens with these
    assert make(width=99).status_code == 422
    assert client.post(f"/api/builds/{slug}/draft/regenerate", json={"generator": "nope", "params": {}}).status_code == 422
    assert len(client.get(f"/api/builds/{slug}").json()["versions"]) == 2                              # a failure adds nothing


def test_empty_build_opens_the_editor_and_saves_v1(client):
    slug = client.post("/api/builds", json={"title": "Blank start", "source": {"kind": "empty"}}).json()["id"]
    opened = client.post(f"/api/builds/{slug}/draft/open")
    assert opened.status_code == 200, opened.text
    assert opened.json()["plan"]["sections"][0]["steps"] == [[]]                 # a truly empty plan

    def edit(view, change):
        done = client.post(f"/api/builds/{slug}/editor/edits", json={"base_revision": view["revision"], "edits": [change]})
        assert done.status_code == 200, done.text
        return done.json()
    added = edit(opened.json(), {"op": "add", "section": "model.ldr", "part": "3001.dat", "colour": 4, "position": [0, 0, 0]})
    moved = edit(added, {"op": "move", "id": added["plan"]["sections"][0]["steps"][0][0]["id"], "position": [20, 0, 0]})
    edit(moved, {"op": "delete", "id": added["plan"]["sections"][0]["steps"][0][0]["id"]})
    refused = client.post(f"/api/builds/{slug}/draft/save")
    assert refused.status_code == 400 and "Add at least one brick" in refused.text
    assert client.post(f"/api/builds/{slug}/editor/undo", json={}).status_code == 200
    saved = client.post(f"/api/builds/{slug}/draft/save")
    assert saved.status_code == 200 and saved.json()["file"] == f"{slug}-v1.mpd", saved.text
    detail = client.get(f"/api/builds/{slug}").json()
    assert [(v["version"], v["origin"]) for v in detail["versions"]] == [(1, "editor")]
    assert detail["source"]["kind"] == "editor" and detail["build"]["source"]["kind"] == "editor"


def test_deleting_a_build_removes_its_versions_folder_and_quick_changes_but_not_an_old_chat(client):
    store = get_store()
    slug = client.post("/api/builds", json={"title": "Doomed build", "source": {"kind": "import"}}).json()["id"]
    for name in ("a.ldr", "b.ldr"):
        assert client.post(f"/api/builds/{slug}/import", json={"filename": name, "content": TINY}).status_code == 200
    chat = store.create_chat("About the doomed build", build_id=slug)
    builds.attach_chat(store, slug, chat["id"])
    store.add_message(chat["id"], {"role": "user", "content": "Build me something"})
    quick = store.create_chat(build_id=slug)
    builds.attach_chat(store, slug, quick["id"])
    store.add_message(quick["id"], {"role": "user", "content": "make it blue", "_fast_path": {"by": "person"}})
    assert len(list(settings.GENERATED_DIR.glob(f"{slug}-v*.ldr"))) == 2

    gone = client.delete(f"/api/builds/{slug}")
    assert gone.status_code == 200 and f"{slug}-v1.ldr" in gone.json()["deleted"]
    assert not list(settings.GENERATED_DIR.glob(f"{slug}-v*"))
    assert not builds.dir_of(store, slug).exists()
    assert client.get(f"/api/builds/{slug}").status_code == 404
    assert slug not in {b["id"] for b in client.get("/api/builds").json()["builds"]}
    assert store.get_chat(quick["id"]) is None
    kept = store.get_chat(chat["id"])
    assert kept is not None and not kept.get("build_id")
    assert client.delete(f"/api/builds/{slug}").status_code == 404
