import hashlib
import json
from datetime import timedelta

import httpx
import pytest
import respx

from app.db import iso, now_utc
from app.platforms.base import PlatformError
from app.platforms.tiktok import API, MB, TikTok, chunk_plan, chunk_ranges, pkce_challenge
from tests.conftest import make_post, no_sleep

UPLOAD = "https://open-upload.tiktokapis.com/upload/?upload_id=1&upload_token=x"
OK = {"error": {"code": "ok", "message": "", "log_id": "L"}}


@pytest.fixture
def tt(settings, db, http):
    db.save_account("tiktok", access_token="TOKEN", refresh_token="REFRESH", account_name="juanma",
                    expires_at=iso(now_utc() + timedelta(hours=20)))
    return TikTok(settings, db, http, sleep=no_sleep)


async def noop(_):
    return None


def status_mock(*statuses):
    return respx.post(f"{API}/post/publish/status/fetch/").mock(side_effect=[
        httpx.Response(200, json={"data": s, **OK}) for s in statuses])


@respx.mock
async def test_draft_mode_uses_inbox_init(tt, db, video):
    init = respx.post(f"{API}/post/publish/inbox/video/init/").mock(return_value=httpx.Response(200, json={
        "data": {"publish_id": "P1", "upload_url": UPLOAD}, **OK}))
    put = respx.put(UPLOAD).mock(return_value=httpx.Response(201))
    status_mock({"status": "PROCESSING_UPLOAD"}, {"status": "SEND_TO_USER_INBOX"})
    direct = respx.post(f"{API}/post/publish/video/init/")
    res = await tt.publish({"text": "hola"}, make_post(db, video), noop)
    assert res.status == "borrador_enviado" and res.external_id == "P1"
    body = json.loads(init.calls[0].request.content)
    size = video.stat().st_size
    assert body == {"source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                    "chunk_size": size, "total_chunk_count": 1}}
    assert put.calls[0].request.headers["Content-Range"] == f"bytes 0-{size - 1}/{size}"
    assert not direct.called


@respx.mock
async def test_manual_mode_does_not_call_api(tt, db, video, settings):
    db.set_setting("tiktok_mode", "manual")
    route = respx.route(host="open.tiktokapis.com")
    post = make_post(db, video)
    res = await tt.publish({"text": "texto para tiktok"}, post, noop)
    assert res.status == "listo_para_subir"
    assert not route.called
    folder = settings.manual_dir / f"publicacion-{post['id']}"
    assert (folder / video.name).read_bytes() == video.read_bytes()
    assert (folder / "texto.txt").read_text(encoding="utf-8") == "texto para tiktok"


@respx.mock
async def test_manual_mode_works_without_connected_account(settings, db, http, video):
    db.set_setting("tiktok_mode", "manual")
    res = await TikTok(settings, db, http).publish({"text": ""}, make_post(db, video), noop)
    assert res.status == "listo_para_subir"


@respx.mock
async def test_direct_mode_uses_self_only(tt, db, video):
    db.set_setting("tiktok_mode", "directo")
    respx.post(f"{API}/post/publish/creator_info/query/").mock(return_value=httpx.Response(200, json={
        "data": {"privacy_level_options": ["SELF_ONLY"], "max_video_post_duration_sec": 600}, **OK}))
    init = respx.post(f"{API}/post/publish/video/init/").mock(return_value=httpx.Response(200, json={
        "data": {"publish_id": "P2", "upload_url": UPLOAD}, **OK}))
    respx.put(UPLOAD).mock(return_value=httpx.Response(201))
    status_mock({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [123]})
    res = await tt.publish({"text": "hola"}, make_post(db, video), noop)
    body = json.loads(init.calls[0].request.content)
    assert body["post_info"]["privacy_level"] == "SELF_ONLY"
    assert body["post_info"]["title"] == "hola"
    assert res.status == "publicado" and res.url == "https://www.tiktok.com/@juanma/video/123"


@respx.mock
async def test_api_error_gives_message(tt, db, video):
    respx.post(f"{API}/post/publish/inbox/video/init/").mock(return_value=httpx.Response(403, json={
        "error": {"code": "spam_risk_too_many_pending_share", "message": "too many pending", "log_id": "L"}}))
    with pytest.raises(PlatformError, match="borradores pendientes"):
        await tt.publish({"text": ""}, make_post(db, video), noop)


@respx.mock
async def test_failed_status(tt, db, video):
    respx.post(f"{API}/post/publish/inbox/video/init/").mock(return_value=httpx.Response(200, json={
        "data": {"publish_id": "P1", "upload_url": UPLOAD}, **OK}))
    respx.put(UPLOAD).mock(return_value=httpx.Response(201))
    status_mock({"status": "FAILED", "fail_reason": "file_format_check_failed"})
    with pytest.raises(PlatformError, match="file_format_check_failed"):
        await tt.publish({"text": ""}, make_post(db, video), noop)


@respx.mock
async def test_invalid_token_marks_expired(tt, db, video):
    respx.post(f"{API}/post/publish/inbox/video/init/").mock(return_value=httpx.Response(401, json={
        "error": {"code": "access_token_invalid", "message": "The access token is invalid", "log_id": "L"}}))
    with pytest.raises(PlatformError) as exc:
        await tt.publish({"text": ""}, make_post(db, video), noop)
    assert exc.value.token_expired and db.get_account("tiktok")["status"] == "vencida"


@respx.mock
async def test_refresh_expired_token(tt, db):
    db.save_account("tiktok", expires_at=iso(now_utc() - timedelta(minutes=1)))
    refresh = respx.post(f"{API}/oauth/token/").mock(return_value=httpx.Response(200, json={
        "access_token": "NEW", "expires_in": 86400, "refresh_token": "R2", "refresh_expires_in": 31536000,
        "open_id": "O", "scope": "user.info.basic,video.upload", "token_type": "Bearer"}))
    assert await tt.ensure_token() == "NEW"
    sent = refresh.calls[0].request.content.decode()
    assert "grant_type=refresh_token" in sent and "refresh_token=REFRESH" in sent
    assert db.get_account("tiktok")["refresh_token"] == "R2"


@respx.mock
async def test_oauth_with_pkce(settings, db, http):
    tt = TikTok(settings, db, http)
    url = tt.authorize_url("S", "VERIFIER")
    assert "code_challenge=" + hashlib.sha256(b"VERIFIER").hexdigest() in url
    assert "code_challenge_method=S256" in url and "client_key=tt-key" in url
    assert "video.publish" not in url
    token = respx.post(f"{API}/oauth/token/").mock(return_value=httpx.Response(200, json={
        "access_token": "A", "expires_in": 86400, "refresh_token": "R", "refresh_expires_in": 1, "open_id": "O"}))
    respx.get(f"{API}/user/info/").mock(return_value=httpx.Response(200, json={
        "data": {"user": {"display_name": "Juanma"}}, **OK}))
    await tt.exchange_code("CODE", "VERIFIER")
    assert "code_verifier=VERIFIER" in token.calls[0].request.content.decode()
    assert db.get_account("tiktok")["account_name"] == "Juanma"


def test_pkce_is_hex_sha256():
    assert pkce_challenge("abc") == hashlib.sha256(b"abc").hexdigest()


def test_chunk_plan_rules():
    assert chunk_plan(3 * MB) == (3 * MB, 1)          # menos de 5 MB: entero
    size = 47 * MB + 123
    cs, n = chunk_plan(size)
    assert 5 * MB <= cs <= 64 * MB and n == 4
    ranges = chunk_ranges(size, cs, n)
    assert ranges[0][0] == 0 and ranges[-1][1] == size - 1
    assert ranges[-1][1] - ranges[-1][0] + 1 <= 128 * MB
    assert sum(e - s + 1 for s, e in ranges) == size


@pytest.mark.parametrize("size", [5 * MB, 7 * MB + 1, 10 * MB, 10 * MB + 1, 15_846_871, 18_997_414,
                                  20 * MB - 1, 20 * MB, 33_577_722, 118_680_400])
def test_chunk_plan_never_declares_less_than_it_sends(size):
    cs, n = chunk_plan(size)
    ranges = chunk_ranges(size, cs, n)
    assert 5 * MB <= cs <= 64 * MB and n == size // cs
    assert n > 1 or cs == size  # una sola parte: el tamaño declarado es el del video
    assert sum(e - s + 1 for s, e in ranges) == size and ranges[-1][1] == size - 1
