import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.db import iso, now_utc

OKV = {"ok": True, "errors": [], "warnings": []}
VALIDATION = {"info": {"duration": 30, "width": 1080, "height": 1920, "size_bytes": 7000, "fps": 30,
                       "video_codec": "h264", "audio_codec": "aac"},
              "platforms": {"instagram": OKV, "youtube": OKV, "tiktok": OKV}}


@pytest.fixture
def client(settings, db, fake_platforms, monkeypatch):
    monkeypatch.setattr(main, "validate_file", lambda path, ffprobe="ffprobe", *a: VALIDATION)
    app = main.create_app(settings, db, fake_platforms, start_scheduler=False)
    with TestClient(app) as c:
        yield c


def upload(client):
    r = client.post("/api/uploads", files={"file": ("mi clip.mp4", b"0" * 5000, "video/mp4")})
    assert r.status_code == 200, r.text
    return r.json()


def wait_final(client, post_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        post = client.get(f"/api/posts/{post_id}").json()
        if all(j["status"] not in ("pendiente", "subiendo", "procesando") for j in post["jobs"]):
            return post
        time.sleep(0.05)
    raise AssertionError("no terminó")


def test_index_and_status(client):
    assert "Clip Uploader" in client.get("/").text
    s = client.get("/api/status").json()
    assert set(s["accounts"]) == {"instagram", "youtube", "tiktok"}
    assert s["accounts"]["youtube"]["redirect_uri"] == "http://localhost:8000/auth/youtube/callback"
    assert s["settings"]["tiktok_mode"] == "borrador"


def test_upload_rejects_other_extensions(client):
    r = client.post("/api/uploads", files={"file": ("x.exe", b"0", "application/octet-stream")})
    assert r.status_code == 400


def test_publish_now_flow(client):
    up = upload(client)
    assert up["validation"]["platforms"]["youtube"]["ok"]
    r = client.post("/api/posts", json={
        "upload_id": up["upload_id"], "filename": up["filename"], "base_text": "hola",
        "targets": {"instagram": {"text": "hola ig"}, "youtube": {"text": "hola yt", "title": "Hola", "privacy": "public"}}})
    assert r.status_code == 200, r.text
    post = wait_final(client, r.json()["id"])
    assert {j["platform"]: j["status"] for j in post["jobs"]} == {"instagram": "publicado", "youtube": "publicado"}
    hist = client.get("/api/posts").json()
    assert hist[0]["id"] == post["id"] and len(hist[0]["jobs"]) == 2


def test_text_limit_enforced(client):
    up = upload(client)
    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": "a.mp4",
                                        "targets": {"instagram": {"text": "x" * 2201}}})
    assert r.status_code == 400 and "2200" in r.json()["detail"]


def test_bad_upload_id_rejected(client):
    r = client.post("/api/posts", json={"upload_id": "../../app.db", "filename": "a",
                                        "targets": {"instagram": {"text": ""}}})
    assert r.status_code == 400


def test_schedule_cancel_and_filters(client):
    up = upload(client)
    when = iso(now_utc() + timedelta(hours=2))
    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": "a.mp4", "scheduled_at": when,
                                        "targets": {"tiktok": {"text": "t"}}})
    job = r.json()["jobs"][0]
    assert job["status"] == "programado"
    assert len(client.get("/api/posts?filter=programadas").json()) == 1
    assert client.post(f"/api/jobs/{job['id']}/cancel").json()["status"] == "cancelado"
    assert client.get("/api/posts?filter=programadas").json() == []
    r = client.post(f"/api/jobs/{job['id']}/reschedule", json={"scheduled_at": iso(now_utc() + timedelta(hours=3))})
    assert r.json()["status"] == "programado"


def test_retry_endpoint(client, fake_platforms):
    fake_platforms["instagram"].fail = True
    up = upload(client)
    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": "a.mp4",
                                        "targets": {"instagram": {"text": ""}, "tiktok": {"text": ""}}})
    post = wait_final(client, r.json()["id"])
    assert len(client.get("/api/posts?filter=error").json()) == 1
    fake_platforms["instagram"].fail = False
    retried = client.post(f"/api/posts/{post['id']}/retry").json()["retried"]
    assert len(retried) == 1
    post = wait_final(client, post["id"])
    assert all(j["status"] == "publicado" for j in post["jobs"])
    assert len(fake_platforms["tiktok"].calls) == 1


def test_settings(client):
    r = client.put("/api/settings", json={"tiktok_mode": "manual", "youtube_shorts_tag": False})
    assert r.json()["tiktok_mode"] == "manual" and r.json()["youtube_shorts_tag"] is False
    assert client.put("/api/settings", json={"tiktok_mode": "otro"}).status_code == 400


def test_oauth_start_and_callback(settings, db, monkeypatch):
    # con plataformas reales para probar el armado de la URL y el canje
    app = main.create_app(settings, db, start_scheduler=False)
    received = {}

    async def fake_exchange(code, verifier=None):
        received.update(code=code, verifier=verifier)
        db.save_account("tiktok", access_token="A", account_name="juanma")

    monkeypatch.setattr(app.state.platforms["tiktok"], "exchange_code", fake_exchange)
    with TestClient(app) as c:
        r = c.get("/auth/tiktok/start", follow_redirects=False)
        assert r.status_code == 307
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == ["http://localhost:8000/auth/tiktok/callback"]
        state = q["state"][0]
        bad = c.get("/auth/tiktok/callback?code=X&state=otro", follow_redirects=False)
        assert bad.status_code == 400
        ok = c.get(f"/auth/tiktok/callback?code=X&state={state}", follow_redirects=False)
        assert ok.status_code == 303 and received["code"] == "X" and received["verifier"]
        assert c.get(f"/auth/tiktok/callback?code=X&state={state}").status_code == 400  # el state se usa una vez
        acc = c.get("/api/status").json()["accounts"]["tiktok"]
        assert acc["connected"] and acc["account_name"] == "juanma"
        assert c.post("/api/accounts/tiktok/disconnect").json()["ok"]


def test_oauth_start_without_credentials(settings, db):
    settings.google_client_id = ""
    app = main.create_app(settings, db, start_scheduler=False)
    with TestClient(app) as c:
        r = c.get("/auth/youtube/start", follow_redirects=False)
        assert r.status_code == 400 and "GOOGLE_CLIENT_ID" in r.text


def test_oauth_denied(settings, db):
    app = main.create_app(settings, db, start_scheduler=False)
    with TestClient(app) as c:
        r = c.get("/auth/instagram/callback?error=access_denied&error_description=El+usuario+canceló")
        assert r.status_code == 400 and "canceló" in r.text


def test_templates_crud(client):
    assert client.get("/api/templates").json() == []
    r = client.post("/api/templates", json={"name": " Hashtags ", "text": "#clip #gaming\n"})
    assert r.status_code == 200, r.text
    tpl = r.json()
    assert tpl["name"] == "Hashtags" and tpl["text"] == "#clip #gaming"
    client.post("/api/templates", json={"name": "firma", "text": "Seguime para más"})
    assert [t["name"] for t in client.get("/api/templates").json()] == ["firma", "Hashtags"]

    r = client.put(f"/api/templates/{tpl['id']}", json={"name": "Hashtags", "text": "#clip"})
    assert r.status_code == 200 and r.json()["text"] == "#clip"

    assert client.delete(f"/api/templates/{tpl['id']}").status_code == 200
    assert [t["name"] for t in client.get("/api/templates").json()] == ["firma"]
    assert client.delete(f"/api/templates/{tpl['id']}").status_code == 404
    assert client.put("/api/templates/999", json={"name": "x", "text": "y"}).status_code == 404


def test_templates_validation(client):
    assert client.post("/api/templates", json={"name": "  ", "text": "algo"}).status_code == 400
    assert client.post("/api/templates", json={"name": "vacía", "text": "   "}).status_code == 400
    assert client.post("/api/templates", json={"name": "x" * 61, "text": "algo"}).status_code == 400
    assert client.post("/api/templates", json={"name": "larga", "text": "a" * 5001}).status_code == 400


def test_metrics_endpoints(client):
    up = upload(client)
    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": up["filename"],
                                        "targets": {"youtube": {"text": "x"}, "tiktok": {"text": "x"}}})
    post = wait_final(client, r.json()["id"])
    jobs = client.post(f"/api/posts/{post['id']}/metrics").json()["jobs"]
    by = {j["platform"]: j for j in jobs}
    assert by["youtube"]["metrics"]["views"] == 100 and by["youtube"]["metrics_at"]
    assert by["tiktok"]["metrics"] is None  # TikTok sin vincular: no se pide
    r = client.post(f"/api/jobs/{by['tiktok']['id']}/metrics")
    assert r.status_code == 400 and "vincul" in r.json()["detail"]
    assert client.put("/api/settings", json={"tiktok_metrics": True}).json()["tiktok_metrics"] is True


def test_interface_files_are_not_cached_stale(client):
    for path in ("/", "/static/app.js", "/static/styles.css"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path


def test_resend_tiktok_draft_endpoint(client, db):
    up = upload(client)
    r = client.post("/api/posts", json={"upload_id": up["upload_id"], "filename": up["filename"], "base_text": "hola",
                                        "targets": {"tiktok": {"text": "hola"}}})
    post = wait_final(client, r.json()["id"])
    job_id = post["jobs"][0]["id"]
    assert client.post(f"/api/jobs/{job_id}/resend").status_code == 400  # está publicado, no es borrador
    db.update_job(job_id, status="borrador_enviado", metrics_id=None)
    assert client.post(f"/api/jobs/{job_id}/resend").status_code == 200
    post = wait_final(client, post["id"])
    assert post["jobs"][0]["attempts"] == 2
