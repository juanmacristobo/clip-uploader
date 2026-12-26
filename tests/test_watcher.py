import os
import time

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.watcher import FolderWatcher, is_candidate
from tests.test_api import VALIDATION


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def folder(tmp_path):
    f = tmp_path / "editados"
    f.mkdir()
    return f


def make_watcher(db, folder, clock):
    return FolderWatcher(db, lambda: folder, stable_seconds=4, clock=clock)


def test_candidates():
    assert is_candidate("Clip 1.MP4") and is_candidate("a.mov")
    assert not is_candidate("a.mp4.part") and not is_candidate("~$a.mp4")
    assert not is_candidate(".hidden.mp4") and not is_candidate("notas.txt")


def test_waits_until_file_stops_changing(db, folder):
    clock = Clock()
    w = make_watcher(db, folder, clock)
    clip = folder / "clip.mp4"
    clip.write_bytes(b"x" * 100)
    (folder / "notas.txt").write_text("hola")
    assert w.scan() == []            # lo ve por primera vez: empieza a esperar
    clock.t += 2
    clip.write_bytes(b"x" * 200)     # sigue creciendo (exportando)
    assert w.scan() == []
    clock.t += 3
    assert w.scan() == []            # quieto hace 3s: todavía no
    clock.t += 2
    added = w.scan()                 # quieto hace 5s: listo
    assert len(added) == 1
    items = db.list_inbox()
    assert [i["filename"] for i in items] == ["clip.mp4"] and items[0]["size"] == 200
    clock.t += 10
    assert w.scan() == []            # no lo vuelve a anotar


def test_empty_file_ignored_and_missing_file_forgotten(db, folder):
    clock = Clock()
    w = make_watcher(db, folder, clock)
    (folder / "vacio.mp4").write_bytes(b"")
    clip = folder / "a.mov"
    clip.write_bytes(b"1" * 10)
    w.scan(); clock.t += 5; w.scan()
    assert [i["filename"] for i in db.list_inbox()] == ["a.mov"]
    clip.unlink()
    w.scan()
    assert db.list_inbox() == []


def test_reexported_file_shows_again(db, folder):
    clock = Clock()
    w = make_watcher(db, folder, clock)
    clip = folder / "a.mp4"
    clip.write_bytes(b"1" * 10)
    w.scan(); clock.t += 5; w.scan()
    item = db.list_inbox()[0]
    db.set_inbox_status(item["id"], "descartado")
    clip.write_bytes(b"2" * 20)
    os.utime(clip, (time.time() + 5, time.time() + 5))
    w.scan(); clock.t += 5; w.scan()
    assert [i["size"] for i in db.list_inbox()] == [20]


def test_already_published_clip_not_new(db, folder):
    db.create_post("viejo.mp4", "/x/viejo.mp4", "", None, {})
    clock = Clock()
    w = make_watcher(db, folder, clock)
    (folder / "viejo.mp4").write_bytes(b"1" * 10)
    w.scan(); clock.t += 5
    assert w.scan() == [] and db.list_inbox() == []


def test_missing_folder_reports_error(db, tmp_path):
    w = FolderWatcher(db, lambda: tmp_path / "no-existe")
    assert w.scan() == [] and "No encuentro" in w.last_error


@pytest.fixture
def client(settings, db, fake_platforms, monkeypatch, folder):
    settings.watch_folder = str(folder)
    monkeypatch.setattr(main, "validate_file", lambda path, ffprobe="ffprobe", *a: VALIDATION)
    app = main.create_app(settings, db, fake_platforms, start_scheduler=False)
    app.state.watcher.stable_seconds = 0
    with TestClient(app) as c:
        yield c


def test_inbox_api_use_and_publish(client, folder, settings, db):
    (folder / "nuevo.mp4").write_bytes(b"v" * 3000)
    client.post("/api/inbox/scan")
    data = client.post("/api/inbox/scan").json()
    assert data["exists"] and data["folder"] == str(folder)
    [item] = data["items"]
    assert item["filename"] == "nuevo.mp4"

    up = client.post(f"/api/inbox/{item['id']}/use").json()
    assert up["filename"] == "nuevo.mp4" and up["inbox_id"] == item["id"]
    assert (settings.uploads_dir / up["upload_id"]).read_bytes() == b"v" * 3000
    assert (folder / "nuevo.mp4").exists()  # el original no se toca

    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": up["filename"],
                                        "inbox_id": up["inbox_id"],
                                        "targets": {"instagram": {"text": "hola"}}})
    assert r.status_code == 200, r.text
    assert client.get("/api/inbox").json()["items"] == []
    assert db.get_inbox(item["id"])["status"] == "usado"


def test_inbox_dismiss_and_settings(client, folder, tmp_path):
    (folder / "a.mp4").write_bytes(b"1" * 10)
    (folder / "b.mp4").write_bytes(b"2" * 10)
    client.post("/api/inbox/scan")
    items = client.post("/api/inbox/scan").json()["items"]
    assert len(items) == 2
    client.post(f"/api/inbox/{items[0]['id']}/dismiss")
    assert len(client.get("/api/inbox").json()["items"]) == 1
    client.post("/api/inbox/dismiss-all")
    assert client.get("/api/inbox").json()["items"] == []

    other = tmp_path / "otra"
    other.mkdir()
    s = client.put("/api/settings", json={"watch_folder": f'"{other}"'}).json()
    assert s["watch_folder"] == str(other) and s["watch_folder_effective"] == str(other)
    assert client.get("/api/inbox").json()["folder"] == str(other)

    client.put("/api/settings", json={"watch_enabled": False})
    d = client.get("/api/inbox").json()
    assert d["enabled"] is False and d["items"] == []


def test_use_missing_file(client, folder):
    clip = folder / "a.mp4"
    clip.write_bytes(b"1" * 10)
    client.post("/api/inbox/scan")
    [item] = client.post("/api/inbox/scan").json()["items"]
    clip.unlink()
    assert client.post(f"/api/inbox/{item['id']}/use").status_code == 404


def test_inbox_use_loads_clip_maker_text(client, folder, settings, db):
    import json
    (folder / "nuevo.mp4").write_bytes(b"x" * 10)
    client.post("/api/inbox/scan")
    [item] = client.post("/api/inbox/scan").json()["items"]  # el .json no aparece como clip
    use = lambda: client.post(f"/api/inbox/{item['id']}/use").json()["suggested"]  # noqa: E731
    assert use() is None
    side = folder / "nuevo.json"
    side.write_text(json.dumps({"app": "clip-maker", "title": "un título", "description": "Qué día",
                                "hashtags": ["vlog", "#argentina", 3, ""]}), encoding="utf-8")
    assert use() == {"title": "un título", "text": "Qué día\n\n#vlog #argentina"}
    side.write_text("{roto", encoding="utf-8")
    assert use() is None
    side.write_text(json.dumps({"title": "de otro programa"}), encoding="utf-8")
    assert use() is None


def test_new_version_replaces_the_old_entry(db, folder):
    clock = Clock()
    w = make_watcher(db, folder, clock)
    clip = folder / "a.mp4"

    def export(size):
        clip.write_bytes(b"1" * size)
        os.utime(clip, (time.time() + size, time.time() + size))
        w.scan(); clock.t += 5; w.scan()
        return [i["size"] for i in db.list_inbox()]
    assert export(10) == [10]
    assert export(20) == [20]  # una sola entrada, la del video actual
    db.create_post("a.mp4", str(clip), "", None, {})
    db.set_inbox_status(db.list_inbox()[0]["id"], "usado")
    assert export(30) == [30]  # ya publicado, pero esta versión es nueva
