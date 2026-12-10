from datetime import timedelta

import httpx
import pytest
import respx

from app.db import iso, now_utc
from app.platforms.base import PlatformError
from app.platforms.youtube import UPLOAD_URL, YouTube, build_metadata
from tests.conftest import make_post, no_sleep

SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=XYZ"


@pytest.fixture
def yt(settings, db, http):
    db.save_account("youtube", access_token="TOKEN", refresh_token="REFRESH",
                    expires_at=iso(now_utc() + timedelta(hours=1)), account_name="Canal")
    return YouTube(settings, db, http, sleep=no_sleep)


async def noop(_):
    return None


def mock_upload(video_id="VID1"):
    init = respx.post(url__startswith=UPLOAD_URL).mock(
        return_value=httpx.Response(200, headers={"Location": SESSION}))
    put = respx.put(SESSION).mock(return_value=httpx.Response(201, json={"id": video_id}))
    return init, put


@respx.mock
async def test_happy_path_public_short(yt, db, video):
    init, put = mock_upload()
    res = await yt.publish({"text": "Mi clip", "title": "Título", "privacy": "public"}, make_post(db, video), noop)
    assert res.status == "publicado" and res.url == "https://www.youtube.com/shorts/VID1"
    import json
    meta = json.loads(init.calls[0].request.content)
    assert meta["status"]["privacyStatus"] == "public" and "publishAt" not in meta["status"]
    assert meta["snippet"]["title"] == "Título"
    assert meta["snippet"]["description"].endswith("#Shorts")
    req = put.calls[0].request
    assert req.headers["Content-Range"] == f"bytes 0-{video.stat().st_size - 1}/{video.stat().st_size}"
    assert init.calls[0].request.headers["Authorization"] == "Bearer TOKEN"


@respx.mock
async def test_scheduled_sends_publish_at_and_private(yt, db, video):
    init, _ = mock_upload()
    when = now_utc() + timedelta(hours=3)
    post = make_post(db, video, scheduled_at=iso(when))
    res = await yt.publish({"text": "x", "title": "t", "privacy": "public"}, post, noop)
    import json
    status = json.loads(init.calls[0].request.content)["status"]
    assert status["privacyStatus"] == "private"
    assert status["publishAt"] == when.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    assert "Programado" in res.note


def test_title_defaults_to_first_line_and_strips_angle_brackets():
    meta = build_metadata({"text": "Hola <mundo>\nmás", "title": ""},
                          {"base_text": "", "filename": "a.mp4"}, add_shorts_tag=False)
    assert meta["snippet"]["title"] == "Hola ‹mundo›"
    assert "#Shorts" not in meta["snippet"]["description"]


@respx.mock
async def test_resumable_308_continues(yt, db, video):
    import app.platforms.youtube as ymod
    ymod_chunk = ymod.CHUNK_SIZE
    ymod.CHUNK_SIZE = 4096
    try:
        respx.post(url__startswith=UPLOAD_URL).mock(return_value=httpx.Response(200, headers={"Location": SESSION}))
        put = respx.put(SESSION).mock(side_effect=[
            httpx.Response(308, headers={"Range": "bytes=0-4095"}),
            httpx.Response(200, json={"id": "V2"}),
        ])
        res = await yt.publish({"text": "x", "title": "t"}, make_post(db, video), noop)
        assert res.external_id == "V2" and put.call_count == 2
        assert put.calls[1].request.headers["Content-Range"].startswith("bytes 4096-")
    finally:
        ymod.CHUNK_SIZE = ymod_chunk


@respx.mock
async def test_api_error(yt, db, video):
    respx.post(url__startswith=UPLOAD_URL).mock(return_value=httpx.Response(403, json={
        "error": {"code": 403, "message": "The user has exceeded the number of videos they may upload.",
                  "errors": [{"reason": "uploadLimitExceeded"}]}}))
    with pytest.raises(PlatformError, match="límite diario"):
        await yt.publish({"text": "x"}, make_post(db, video), noop)


@respx.mock
async def test_401_marks_expired(yt, db, video):
    respx.post(url__startswith=UPLOAD_URL).mock(return_value=httpx.Response(401, json={
        "error": {"code": 401, "message": "Invalid Credentials"}}))
    with pytest.raises(PlatformError) as exc:
        await yt.publish({"text": "x"}, make_post(db, video), noop)
    assert exc.value.token_expired and db.get_account("youtube")["status"] == "vencida"


@respx.mock
async def test_refresh_expired_token_before_upload(yt, db, video):
    db.save_account("youtube", expires_at=iso(now_utc() - timedelta(minutes=1)))
    refresh = respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "NEW", "expires_in": 3599}))
    init, _ = mock_upload()
    await yt.publish({"text": "x", "title": "t"}, make_post(db, video), noop)
    assert "grant_type=refresh_token" in refresh.calls[0].request.content.decode()
    assert init.calls[0].request.headers["Authorization"] == "Bearer NEW"
    assert db.get_account("youtube")["refresh_token"] == "REFRESH"  # se conserva


@respx.mock
async def test_revoked_refresh_token(yt, db):
    db.save_account("youtube", expires_at=iso(now_utc() - timedelta(minutes=1)))
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."}))
    with pytest.raises(PlatformError) as exc:
        await yt.ensure_token()
    assert exc.value.token_expired


@respx.mock
async def test_oauth_exchange(settings, db, http):
    yt = YouTube(settings, db, http)
    url = yt.authorize_url("S")
    assert "access_type=offline" in url and "youtube.upload" in url and "prompt=consent" in url
    respx.post("https://oauth2.googleapis.com/token").mock(return_value=httpx.Response(200, json={
        "access_token": "A", "refresh_token": "R", "expires_in": 3599}))
    respx.get("https://www.googleapis.com/youtube/v3/channels").mock(return_value=httpx.Response(200, json={
        "items": [{"id": "UC1", "snippet": {"title": "Mi canal"}}]}))
    await yt.exchange_code("CODE")
    acc = db.get_account("youtube")
    assert acc["refresh_token"] == "R" and acc["account_name"] == "Mi canal"
