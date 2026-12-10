import time
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
import pytest
import respx

from app.db import iso, now_utc
from app.platforms.base import PlatformError
from app.platforms.instagram import Instagram
from tests.conftest import make_post, no_sleep

G = "https://graph.instagram.com/v24.0"


class FakeTunnel:
    def __init__(self):
        self.opened = 0
        self.closed = 0

    def __call__(self, path):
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
    p = Instagram(settings, db, http, sleep=no_sleep, tunnel_factory=tunnel)
    db.save_account("instagram", access_token="TOKEN", account_id="1784",
                    expires_at=iso(now_utc() + timedelta(days=50)), account_name="juanma",
                    extra={"token_obtained_at": time.time() - 3 * 86400})
    return p


async def collect(states):
    async def on_status(s):
        states.append(s)
    return on_status


@respx.mock
async def test_happy_path(ig, db, video, tunnel):
    create = respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    status = respx.get(f"{G}/C1").mock(side_effect=[
        httpx.Response(200, json={"status_code": "IN_PROGRESS"}),
        httpx.Response(200, json={"status_code": "FINISHED"}),
    ])
    publish = respx.post(f"{G}/1784/media_publish").mock(return_value=httpx.Response(200, json={"id": "M1"}))
    respx.get(f"{G}/M1").mock(return_value=httpx.Response(200, json={"permalink": "https://instagram.com/reel/x"}))
    post = make_post(db, video)
    states = []
    res = await ig.publish({"text": "hola #reel"}, post, await collect(states))
    assert res.status == "publicado" and res.url == "https://instagram.com/reel/x"
    body = create.calls[0].request.content.decode()
    assert "media_type=REELS" in body and "video_url=https%3A%2F%2Ffake.trycloudflare.com" in body
    assert "caption=hola+%23reel" in body
    assert status.call_count == 2 and publish.called
    assert tunnel.opened == 1 and tunnel.closed == 1
    assert states == ["procesando"]


@respx.mock
async def test_processing_error_closes_tunnel(ig, db, video, tunnel):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.get(f"{G}/C1").mock(return_value=httpx.Response(200, json={"status_code": "ERROR", "status": "Error: video inválido"}))
    publish = respx.post(f"{G}/1784/media_publish")
    with pytest.raises(PlatformError, match="no pudo procesar"):
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert tunnel.closed == 1 and not publish.called


@respx.mock
async def test_api_error_message(ig, db, video, tunnel):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(400, json={
        "error": {"message": "Invalid parameter", "code": 100, "error_user_msg": "El video no cumple los requisitos"}}))
    with pytest.raises(PlatformError, match="El video no cumple los requisitos"):
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert tunnel.closed == 1


@respx.mock
async def test_revoked_token_marks_account_expired(ig, db, video):
    respx.post(f"{G}/1784/media").mock(return_value=httpx.Response(400, json={
        "error": {"message": "Error validating access token", "code": 190}}))
    with pytest.raises(PlatformError) as exc:
        await ig.publish({"text": ""}, make_post(db, video), await collect([]))
    assert exc.value.token_expired
    assert db.get_account("instagram")["status"] == "vencida"


@respx.mock
async def test_refreshes_token_close_to_expiry(ig, db, video):
    db.save_account("instagram", expires_at=iso(now_utc() + timedelta(days=2)))
    refresh = respx.get("https://graph.instagram.com/refresh_access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "NEW", "expires_in": 5184000}))
    token = await ig.ensure_token()
    assert refresh.called and token == "NEW"
    acc = db.get_account("instagram")
    assert acc["access_token"] == "NEW" and acc["status"] == "conectada"


@respx.mock
async def test_failed_refresh_marks_expired(ig, db):
    db.save_account("instagram", expires_at=iso(now_utc() - timedelta(days=1)))
    respx.get("https://graph.instagram.com/refresh_access_token").mock(
        return_value=httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}}))
    with pytest.raises(PlatformError) as exc:
        await ig.ensure_token()
    assert exc.value.token_expired and "Reconectá" in exc.value.message
    assert db.get_account("instagram")["status"] == "vencida"


@respx.mock
async def test_oauth_exchange(settings, db, http):
    ig = Instagram(settings, db, http)
    url = ig.authorize_url("STATE")
    assert "client_id=ig-id" in url and "instagram_business_content_publish" in url
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fauth%2Finstagram%2Fcallback" in url
    respx.post("https://api.instagram.com/oauth/access_token").mock(return_value=httpx.Response(200, json={
        "data": [{"access_token": "SHORT", "user_id": "999", "permissions": "x"}]}))
    respx.get("https://graph.instagram.com/access_token").mock(return_value=httpx.Response(200, json={
        "access_token": "LONG", "token_type": "bearer", "expires_in": 5183944}))
    respx.get(f"{G}/me").mock(return_value=httpx.Response(200, json={"user_id": "1784", "username": "juanma"}))
    await ig.exchange_code("CODE#_")
    acc = db.get_account("instagram")
    assert acc["access_token"] == "LONG" and acc["account_id"] == "1784" and acc["account_name"] == "juanma"
    assert "code=CODE&" in respx.calls[0].request.content.decode() + "&"
