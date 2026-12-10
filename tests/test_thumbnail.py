"""Miniatura de YouTube: cuadro con ffmpeg, imagen propia, thumbnails.set y vista previa."""
import json
import shutil
import sqlite3
import subprocess
from datetime import timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

import app.main as main
from app.db import Database, iso, now_utc
from app.platforms.youtube import API, THUMBNAIL_URL, UPLOAD_URL, YouTube
from app.thumbnail import ThumbnailError, extract_frame, image_kind
from tests.conftest import make_post, no_sleep

SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=XYZ"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
JPG = b"\xff\xd8\xff\xe0" + b"0" * 100
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg no instalado")


async def noop(_):
    return None


@pytest.fixture
def yt(settings, db, http):
    db.save_account("youtube", access_token="TOKEN", refresh_token="REFRESH",
                    expires_at=iso(now_utc() + timedelta(hours=1)), account_name="Canal")
    return YouTube(settings, db, http, sleep=no_sleep)


@pytest.fixture
def real_clip(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg no instalado")
    out = tmp_path / "real.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=270x480:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def mock_upload():
    respx.post(url__startswith=UPLOAD_URL).mock(return_value=httpx.Response(200, headers={"Location": SESSION}))
    respx.put(SESSION).mock(return_value=httpx.Response(201, json={"id": "VID1"}))


def processing(*statuses):
    return respx.get(f"{API}/videos").mock(side_effect=[
        httpx.Response(200, json={"items": [{"processingDetails": {"processingStatus": s}}]}) for s in statuses])


@respx.mock
async def test_thumbnail_waits_for_processing_then_sets(yt, db, video, tmp_path):
    img = tmp_path / "t.png"; img.write_bytes(PNG)
    mock_upload()
    poll = processing("processing", "processing", "succeeded")
    setr = respx.post(url__startswith=THUMBNAIL_URL).mock(return_value=httpx.Response(200, json={"items": []}))
    res = await yt.publish({"text": "x", "title": "t", "thumbnail": str(img)}, make_post(db, video), noop)
    assert res.status == "publicado" and "Miniatura puesta" in res.note
    assert poll.call_count == 3
    req = setr.calls[0].request
    assert req.url.params["videoId"] == "VID1" and req.headers["Content-Type"] == "image/png"
    assert req.content == PNG


@respx.mock
async def test_thumbnail_403_keeps_video_published_with_note(yt, db, video, tmp_path):
    img = tmp_path / "t.jpg"; img.write_bytes(JPG)
    mock_upload()
    processing("succeeded")
    respx.post(url__startswith=THUMBNAIL_URL).mock(return_value=httpx.Response(403, json={
        "error": {"code": 403, "message": "The authenticated user doesn't have permissions to upload and set custom video thumbnails.",
                  "errors": [{"reason": "forbidden"}]}}))
    res = await yt.publish({"text": "x", "title": "t", "thumbnail": str(img)}, make_post(db, video), noop)
    assert res.status == "publicado" and "youtube.com/verify" in res.note


@respx.mock
async def test_thumbnail_skipped_when_processing_failed(yt, db, video, tmp_path):
    img = tmp_path / "t.jpg"; img.write_bytes(JPG)
    mock_upload()
    processing("failed")
    setr = respx.post(url__startswith=THUMBNAIL_URL)
    res = await yt.publish({"text": "x", "title": "t", "thumbnail": str(img)}, make_post(db, video), noop)
    assert res.status == "publicado" and "no pudo procesar" in res.note and not setr.called


@respx.mock
async def test_no_thumbnail_no_extra_calls(yt, db, video):
    mock_upload()
    poll = respx.get(f"{API}/videos")
    res = await yt.publish({"text": "x", "title": "t"}, make_post(db, video), noop)
    assert res.note is None and not poll.called


def test_image_kind():
    assert image_kind(PNG[:8]) == "png" and image_kind(JPG[:8]) == "jpg" and image_kind(b"GIF89a..") is None


@needs_ffmpeg
def test_extract_frame_real_video(real_clip, tmp_path):
    out = tmp_path / "f.jpg"
    data = extract_frame(real_clip, 1.5, out=out)
    assert data.startswith(b"\xff\xd8") and out.read_bytes() == data
    with pytest.raises(ThumbnailError):
        extract_frame(tmp_path / "no-existe.mp4", 1)


def test_old_database_gets_thumbnail_column(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, post_id INTEGER, platform TEXT, status TEXT)")
    con.commit(); con.close()
    db = Database(path)
    cols = {r["name"] for r in db.all("PRAGMA table_info(jobs)")}
    assert "thumbnail" in cols
    db.close()


# --- API ---
VALIDATION = {"info": {"duration": 3}, "platforms": {n: {"ok": True, "errors": [], "warnings": []}
                                                     for n in ("instagram", "youtube", "tiktok")}}


@pytest.fixture
def client(settings, db, fake_platforms, monkeypatch):
    monkeypatch.setattr(main, "validate_file", lambda path, ffprobe="ffprobe", *a: VALIDATION)
    with TestClient(main.create_app(settings, db, fake_platforms, start_scheduler=False)) as c:
        yield c


def put_clip(client, settings, real_clip):
    upload_id = "a" * 32 + ".mp4"
    shutil.copy(real_clip, settings.uploads_dir / upload_id)
    return upload_id


@needs_ffmpeg
def test_frame_preview_endpoint(client, settings, real_clip):
    upload_id = put_clip(client, settings, real_clip)
    r = client.get(f"/api/uploads/{upload_id}/frame?t=1.2")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"


@needs_ffmpeg
def test_post_with_frame_thumbnail(client, settings, db, real_clip):
    upload_id = put_clip(client, settings, real_clip)
    r = client.post("/api/posts", json={"upload_id": upload_id, "filename": "a.mp4", "targets": {
        "youtube": {"text": "x", "title": "t", "thumbnail_time": 2.0}, "instagram": {"text": "x"}}})
    assert r.status_code == 200, r.text
    jobs = {j["platform"]: j for j in r.json()["jobs"]}
    thumb = jobs["youtube"]["thumbnail"]
    assert thumb and thumb.endswith(".jpg") and open(thumb, "rb").read(2) == b"\xff\xd8"
    assert jobs["instagram"]["thumbnail"] is None


def test_thumbnail_image_upload_and_use(client, settings):
    bad = client.post("/api/thumbnails", files={"file": ("x.gif", b"GIF89a....", "image/gif")})
    assert bad.status_code == 400
    r = client.post("/api/thumbnails", files={"file": ("tapa.png", PNG, "image/png")})
    assert r.status_code == 200
    image_id = r.json()["image_id"]
    assert image_id.endswith(".png")
    upload_id = "b" * 32 + ".mp4"
    (settings.uploads_dir / upload_id).write_bytes(b"0" * 100)
    r = client.post("/api/posts", json={"upload_id": upload_id, "filename": "a.mp4", "targets": {
        "youtube": {"text": "x", "thumbnail_image": image_id}}})
    assert r.status_code == 200, r.text
    assert r.json()["jobs"][0]["thumbnail"] == str(settings.uploads_dir / image_id)
    r = client.post("/api/posts", json={"upload_id": upload_id, "filename": "a.mp4", "targets": {
        "youtube": {"text": "x", "thumbnail_image": "../app.db"}}})
    assert r.status_code == 400
