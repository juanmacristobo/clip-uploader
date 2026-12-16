from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from app.db import iso, now_utc
from app.platforms.base import PlatformError
from app.platforms.instagram import Instagram
from tests.conftest import make_post, no_sleep

G = "https://graph.facebook.com/v24.0"
RUP = "https://rupload.facebook.com/ig-api-upload/v24.0"


class FakeTunnel:
    def __init__(self):
        self.opened = 0
        self.closed = 0

    def __call__(self, path, progress=None):
        @asynccontextmanager
        async def cm():
            self.opened += 1
            try:
                yield f"https://fake.trycloudflare.com/m/token{path.suffix}"
            finally:
                self.closed += 1
        return cm()


@pytest.fixture
def tunnel():
    return FakeTunnel()


@pytest.fixture
def ig(settings, db, http, tunnel):
    settings.instagram_config_id = "CFG"
    db.save_account("instagram", access_token="TOKEN", account_id="1784", expires_at=None, account_name="juanma")
    return Instagram(settings, db, http, sleep=no_sleep, tunnel_factory=tunnel)


async def collect(states):
    async def on_status(s, note=None):
        if note is None:  # las notas de progreso no cuentan como cambio de estado
            states.append(s)
    return on_status


def mock_finish_and_publish():
    status = respx.get(f"{G}/C1").mock(side_effect=[
        httpx.Response(200, json={"status_code": "IN_PROGRESS"}),
        httpx.Response(200, json={"status_code": "FINISHED"}),
    ])
    publish = respx.post(f"{G}/1784/media_publish").mock(return_value=httpx.Response(200, json={"id": "M1"}))
    respx.get(f"{G}/M1").mock(return_value=httpx.Response(200, json={"permalink": "https://instagram.com/reel/x"}))
    return status, publish


@respx.mock
async def test_resumable_happy_path(ig, db, video, tunnel):
    create = respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1", "uri": f"{RUP}/C1"}))
    upload = respx.post(f"{RUP}/C1").mock(return_value=httpx.Response(200, json={"success": True, "message": "Upload successful."}))
    status, publish = mock_finish_and_publish()
    states = []
    res = await ig.publish({"text": "hola #reel"}, make_post(db, video), await collect(states))
    assert res.status == "publicado" and res.url == "https://instagram.com/reel/x"
    body = parse_qs(create.calls[0].request.content.decode())
    assert body["media_type"] == ["REELS"] and body["upload_type"] == ["resumable"]
    assert body["caption"] == ["hola #reel"] and "video_url" not in body
    req = upload.calls[0].request
    assert req.headers["Authorization"] == "OAuth TOKEN"
    assert req.headers["offset"] == "0" and req.headers["file_size"] == str(video.stat().st_size)
    assert req.content == video.read_bytes()
    assert parse_qs(publish.calls[0].request.content.decode())["creation_id"] == ["C1"]
    assert status.call_count == 2 and tunnel.opened == 0
    assert states == ["procesando"]


@respx.mock
async def test_resumable_failure_without_cloudflared_explains_plan_b(ig, db, video, monkeypatch):
    monkeypatch.setattr(ig, "tunnel_available", lambda: False)
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.post(f"{RUP}/C1").mock(return_value=httpx.Response(400, json={
        "debug_info": {"retriable": False, "type": "ProcessingFailedError", "message": "Request processing failed"}}))
    with pytest.raises(PlatformError, match="Request processing failed.*cloudflared"):
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))


@respx.mock
async def test_resumable_failure_falls_back_to_tunnel(ig, db, video, tunnel, monkeypatch):
    monkeypatch.setattr(ig, "tunnel_available", lambda: True)
    create = respx.post(f"{G}/1784/media").mock(side_effect=[
        httpx.Response(200, json={"id": "C0"})] * 3 + [httpx.Response(200, json={"id": "C1"})])
    direct = respx.post(f"{RUP}/C0").mock(return_value=httpx.Response(400, json={
        "debug_info": {"retriable": False, "message": "Request processing failed"}}))
    mock_finish_and_publish()
    res = await ig.publish({"text": "x"}, make_post(db, video), await collect([]))
    assert res.status == "publicado" and "túnel" in res.note
    assert direct.call_count == 3  # la directa se prueba 3 veces antes del túnel
    assert "video_url" in parse_qs(create.calls[3].request.content.decode())
    assert tunnel.opened == 1 and tunnel.closed == 1


@respx.mock
async def test_resumable_uses_returned_uri(ig, db, video):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={
        "id": "C1", "uri": "https://rupload.facebook.com/ig-api-upload/v25.0/C1"}))
    up = respx.post("https://rupload.facebook.com/ig-api-upload/v25.0/C1").mock(
        return_value=httpx.Response(200, json={"success": True}))
    mock_finish_and_publish()
    await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert up.called


@respx.mock
async def test_tunnel_plan_b(ig, settings, db, video, tunnel):
    settings.instagram_upload = "tunnel"
    create = respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    mock_finish_and_publish()
    res = await ig.publish({"text": "x"}, make_post(db, video), await collect([]))
    assert res.status == "publicado"
    body = parse_qs(create.calls[0].request.content.decode())
    assert body["video_url"][0].startswith("https://fake.trycloudflare.com/m/")
    assert tunnel.opened == 1 and tunnel.closed == 1


@respx.mock
async def test_tunnel_closes_on_processing_error(ig, settings, db, video, tunnel):
    settings.instagram_upload = "tunnel"
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.get(f"{G}/C1").mock(return_value=httpx.Response(200, json={"status_code": "ERROR", "status": "Error: video inválido"}))
    publish = respx.post(f"{G}/1784/media_publish")
    with pytest.raises(PlatformError, match="no pudo procesar"):
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert tunnel.closed == 1 and not publish.called


@respx.mock
async def test_api_error_message(ig, db, video):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(400, json={
        "error": {"message": "Invalid parameter", "code": 100, "error_user_msg": "El video no cumple los requisitos"}}))
    with pytest.raises(PlatformError, match="El video no cumple los requisitos"):
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))


@respx.mock
async def test_revoked_token_marks_account_expired(ig, db, video):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(400, json={
        "error": {"message": "Error validating access token", "code": 190}}))
    with pytest.raises(PlatformError) as exc:
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert exc.value.token_expired
    assert db.get_account("instagram")["status"] == "vencida"


async def test_never_expiring_token_is_not_refreshed(ig):
    assert await ig.ensure_token() == "TOKEN"  # sin llamadas HTTP (respx no está activo)


@respx.mock
async def test_refreshes_user_token_close_to_expiry(ig, db):
    db.save_account("instagram", expires_at=iso(now_utc() + timedelta(days=2)))
    refresh = respx.get(f"{G}/oauth/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "NEW", "expires_in": 5184000}))
    assert await ig.ensure_token() == "NEW"
    assert "grant_type=fb_exchange_token" in str(refresh.calls[0].request.url)


@respx.mock
async def test_failed_refresh_marks_expired(ig, db):
    db.save_account("instagram", expires_at=iso(now_utc() - timedelta(days=1)))
    respx.get(f"{G}/oauth/access_token").mock(
        return_value=httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}}))
    with pytest.raises(PlatformError) as exc:
        await ig.ensure_token()
    assert exc.value.token_expired and "Reconectá" in exc.value.message
    assert db.get_account("instagram")["status"] == "vencida"


def test_authorize_url_uses_config_id(settings, db):
    settings.instagram_config_id = "CFG123"
    q = parse_qs(urlparse(Instagram(settings, db).authorize_url("STATE")).query)
    assert q["config_id"] == ["CFG123"] and q["client_id"] == ["ig-id"] and q["state"] == ["STATE"]
    assert q["redirect_uri"] == ["http://localhost:8000/auth/instagram/callback"]
    assert q["response_type"] == ["code"]


@respx.mock
async def test_oauth_system_user_token_and_assigned_account(settings, db, http):
    ig = Instagram(settings, db, http)
    respx.get(f"{G}/oauth/access_token").mock(return_value=httpx.Response(200, json={
        "access_token": "SYS", "token_type": "bearer"}))  # system user "Never": sin expires_in
    respx.get(f"{G}/me/assigned_instagram_accounts").mock(return_value=httpx.Response(200, json={
        "data": [{"id": "1784", "username": "juanma"}]}))
    await ig.exchange_code("CODE")
    acc = db.get_account("instagram")
    assert acc["access_token"] == "SYS" and acc["expires_at"] is None
    assert acc["account_id"] == "1784" and acc["account_name"] == "juanma"


@respx.mock
async def test_oauth_user_token_via_page(settings, db, http):
    ig = Instagram(settings, db, http)
    respx.get(f"{G}/oauth/access_token").mock(side_effect=[
        httpx.Response(200, json={"access_token": "SHORT", "expires_in": 3600}),
        httpx.Response(200, json={"access_token": "LONG", "expires_in": 5184000}),
    ])
    respx.get(f"{G}/me/assigned_instagram_accounts").mock(return_value=httpx.Response(400, json={
        "error": {"message": "Unknown path", "code": 2500}}))
    respx.get(f"{G}/me/accounts").mock(return_value=httpx.Response(200, json={
        "data": [{"name": "Página", "instagram_business_account": {"id": "1785", "username": "jm"}}]}))
    await ig.exchange_code("CODE")
    acc = db.get_account("instagram")
    assert acc["access_token"] == "LONG" and acc["account_id"] == "1785" and acc["expires_at"]


@respx.mock
async def test_oauth_no_ig_account_found(settings, db, http):
    ig = Instagram(settings, db, http)
    respx.get(f"{G}/oauth/access_token").mock(return_value=httpx.Response(200, json={"access_token": "SYS"}))
    respx.get(f"{G}/me/assigned_instagram_accounts").mock(return_value=httpx.Response(200, json={"data": []}))
    respx.get(f"{G}/me/accounts").mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(PlatformError, match="INSTAGRAM_USER_ID"):
        await ig.exchange_code("CODE")


@respx.mock
async def test_oauth_with_manual_user_id(settings, db, http):
    settings.instagram_user_id = "999"
    ig = Instagram(settings, db, http)
    respx.get(f"{G}/oauth/access_token").mock(return_value=httpx.Response(200, json={"access_token": "SYS"}))
    respx.get(f"{G}/999").mock(return_value=httpx.Response(200, json={"username": "juanma"}))
    await ig.exchange_code("CODE")
    assert db.get_account("instagram")["account_id"] == "999"


@respx.mock
async def test_https_bridge_redirect_used_in_dialog_and_exchange(settings, db, http):
    bridge = "https://juanmacristobo.github.io/cb/instagram.html"
    settings.instagram_redirect_uri = bridge
    ig = Instagram(settings, db, http)
    assert parse_qs(urlparse(ig.authorize_url("S")).query)["redirect_uri"] == [bridge]
    token = respx.get(f"{G}/oauth/access_token").mock(return_value=httpx.Response(200, json={"access_token": "SYS"}))
    respx.get(f"{G}/me/assigned_instagram_accounts").mock(return_value=httpx.Response(200, json={
        "data": [{"id": "1784", "username": "juanma"}]}))
    await ig.exchange_code("CODE")
    assert parse_qs(urlparse(str(token.calls[0].request.url)).query)["redirect_uri"] == [bridge]


def make_long_post(db, video, seconds=73):
    post_id = db.create_post(video.name, str(video), "x", None, {"info": {"duration": seconds}})
    return db.get_post(post_id)


@respx.mock
async def test_long_clip_goes_straight_to_tunnel(ig, db, video, tunnel, monkeypatch):
    monkeypatch.setattr(ig, "tunnel_available", lambda: True)
    create = respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    upload = respx.post(f"{RUP}/C1")
    mock_finish_and_publish()
    res = await ig.publish({"text": "x"}, make_long_post(db, video), await collect([]))
    assert res.status == "publicado" and "más de 40 s" in res.note
    body = parse_qs(create.calls[0].request.content.decode())
    assert "video_url" in body and "upload_type" not in body
    assert not upload.called and tunnel.opened == 1


@respx.mock
async def test_long_clip_without_cloudflared_still_tries_direct(ig, db, video, tunnel, monkeypatch):
    monkeypatch.setattr(ig, "tunnel_available", lambda: False)
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1", "uri": f"{RUP}/C1"}))
    up = respx.post(f"{RUP}/C1").mock(return_value=httpx.Response(200, json={"success": True}))
    mock_finish_and_publish()
    await ig.publish({"text": ""}, make_long_post(db, video), await collect([]))
    assert up.called and tunnel.opened == 0


@respx.mock
async def test_direct_failure_reason_kept_when_tunnel_fails(ig, db, video, monkeypatch):
    from app.tunnel import TunnelError

    def broken_tunnel(path, progress=None):
        @asynccontextmanager
        async def cm():
            raise TunnelError("Probé 3 túneles y ninguno funcionó.")
            yield  # pragma: no cover
        return cm()

    ig.tunnel_factory = broken_tunnel
    monkeypatch.setattr(ig, "tunnel_available", lambda: True)
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C0"}))
    respx.post(f"{RUP}/C0").mock(return_value=httpx.Response(400, json={
        "debug_info": {"retriable": False, "message": "Request processing failed"}}))
    with pytest.raises(PlatformError) as exc:
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert exc.value.retriable
    assert "ninguno funcionó" in exc.value.message and "Request processing failed" in exc.value.message


@respx.mock
async def test_direct_upload_is_retried_before_tunnel(ig, db, video, tunnel, monkeypatch):
    monkeypatch.setattr(ig, "tunnel_available", lambda: True)
    respx.post(f"{G}/1784/media").mock(side_effect=[
        httpx.Response(200, json={"id": "C0", "uri": f"{RUP}/C0"}),
        httpx.Response(200, json={"id": "C1", "uri": f"{RUP}/C1"})])
    respx.post(f"{RUP}/C0").mock(return_value=httpx.Response(400, json={
        "debug_info": {"retriable": False, "message": "Request processing failed"}}))
    respx.post(f"{RUP}/C1").mock(return_value=httpx.Response(200, json={"success": True}))
    mock_finish_and_publish()
    res = await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert res.status == "publicado" and res.note is None and tunnel.opened == 0


@respx.mock
async def test_tunnel_reports_progress_notes(ig, settings, db, video, tunnel):
    settings.instagram_upload = "tunnel"
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    mock_finish_and_publish()
    notes = []

    async def on_status(status, note=None):
        if note:
            notes.append(note)

    await ig.publish({"text": ""}, make_post(db, video), on_status)
    assert any("Túnel listo" in n for n in notes)
    assert any("bajando y procesando" in n for n in notes)
