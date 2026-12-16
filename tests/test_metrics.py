"""Métricas por red: YouTube, Instagram, TikTok, guardado en la base y vínculo de TikTok por link."""
import json
import sqlite3
from datetime import timedelta

import httpx
import pytest
import respx

from app import db as st
from app.db import Database, iso, now_utc
from app.platforms.base import Metrics, PlatformError
from app.platforms.instagram import Instagram
from app.platforms.tiktok import API as TT_API
from app.platforms.tiktok import TikTok, video_id_from_link
from app.platforms.youtube import API as YT_API
from app.platforms.youtube import YouTube
from app.service import Publisher
from tests.conftest import make_post, no_sleep

G = "https://graph.facebook.com/v24.0"
OK = {"error": {"code": "ok", "message": "", "log_id": "L"}}
SOON = lambda: iso(now_utc() + timedelta(hours=5))


@pytest.fixture
def yt(settings, db, http):
    db.save_account("youtube", access_token="TOKEN", refresh_token="R", expires_at=SOON())
    return YouTube(settings, db, http, sleep=no_sleep)


@pytest.fixture
def ig(settings, db, http):
    db.save_account("instagram", access_token="IGTOKEN", account_id="IG1")
    return Instagram(settings, db, http, sleep=no_sleep, tunnel_factory=lambda p: None)


@pytest.fixture
def tt(settings, db, http):
    db.save_account("tiktok", access_token="TT", refresh_token="R", expires_at=SOON(), account_name="juanma",
                    extra={"scope": "user.info.basic,video.upload,video.list"})
    return TikTok(settings, db, http, sleep=no_sleep)


# --- YouTube ---
@respx.mock
async def test_youtube_statistics(yt):
    route = respx.get(f"{YT_API}/videos").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "V1", "statistics": {"viewCount": "1234", "likeCount": "56", "commentCount": "7"}}]}))
    m = await yt.fetch_metrics({"external_id": "V1"})
    assert (m.views, m.likes, m.comments, m.shares) == (1234, 56, 7, None)
    req = route.calls[0].request
    assert req.url.params["part"] == "statistics" and req.url.params["id"] == "V1"
    assert req.headers["Authorization"] == "Bearer TOKEN"


@respx.mock
async def test_youtube_hidden_likes_and_missing_video(yt):
    respx.get(f"{YT_API}/videos").mock(side_effect=[
        httpx.Response(200, json={"items": [{"statistics": {"viewCount": "10", "commentCount": "0"}}]}),
        httpx.Response(200, json={"items": []})])
    m = await yt.fetch_metrics({"external_id": "V1"})
    assert m.views == 10 and m.likes is None and "ocultos" in m.note
    with pytest.raises(PlatformError, match="no encontró"):
        await yt.fetch_metrics({"external_id": "V1"})


@respx.mock
async def test_youtube_insufficient_scope(yt):
    respx.get(f"{YT_API}/videos").mock(return_value=httpx.Response(403, json={
        "error": {"code": 403, "message": "Request had insufficient authentication scopes."}}))
    with pytest.raises(PlatformError, match="youtube.readonly"):
        await yt.fetch_metrics({"external_id": "V1"})


# --- Instagram ---
@respx.mock
async def test_instagram_basic_and_insights(ig):
    respx.get(f"{G}/M1").mock(return_value=httpx.Response(200, json={"like_count": 9, "comments_count": 2}))
    ins = respx.get(f"{G}/M1/insights").mock(return_value=httpx.Response(200, json={"data": [
        {"name": "views", "values": [{"value": 321}]}, {"name": "shares", "values": [{"value": 4}]}]}))
    m = await ig.fetch_metrics({"external_id": "M1"})
    assert (m.views, m.likes, m.comments, m.shares, m.note) == (321, 9, 2, 4, None)
    assert ins.calls[0].request.url.params["metric"] == "views,shares"


@respx.mock
async def test_instagram_without_insights_permission_still_shows_likes(ig):
    respx.get(f"{G}/M1").mock(return_value=httpx.Response(200, json={"like_count": 9, "comments_count": 2}))
    respx.get(f"{G}/M1/insights").mock(return_value=httpx.Response(403, json={
        "error": {"message": "(#10) Application does not have permission for this action", "code": 10}}))
    m = await ig.fetch_metrics({"external_id": "M1"})
    assert m.likes == 9 and m.views is None and "instagram_manage_insights" in m.note


# --- TikTok ---
def test_video_id_from_link():
    assert video_id_from_link("https://www.tiktok.com/@juanma/video/7350000000000000001?is_from_webapp=1") \
        == "7350000000000000001"
    assert video_id_from_link("7350000000000000001") == "7350000000000000001"
    assert video_id_from_link("https://vm.tiktok.com/ZMabc/") is None


@respx.mock
async def test_tiktok_video_query(tt):
    route = respx.post(f"{TT_API}/video/query/").mock(return_value=httpx.Response(200, json={
        "data": {"videos": [{"id": "735", "view_count": 1000, "like_count": 50, "comment_count": 3,
                             "share_count": 2}]}, **OK}))
    m = await tt.fetch_metrics({"metrics_id": "735", "external_id": "PUBLISH1"})
    assert (m.views, m.likes, m.comments, m.shares) == (1000, 50, 3, 2)
    req = route.calls[0].request
    assert json.loads(req.content) == {"filters": {"video_ids": ["735"]}}
    assert "view_count" in req.url.params["fields"]


async def test_tiktok_needs_link_and_scope(tt, db):
    with pytest.raises(PlatformError, match="vincular"):
        await tt.fetch_metrics({"external_id": "PUBLISH1"})
    db.save_account("tiktok", extra={"scope": "user.info.basic,video.upload"})
    with pytest.raises(PlatformError, match="video.list"):
        await tt.fetch_metrics({"metrics_id": "735"})


def test_tiktok_scopes_follow_setting(tt, db):
    assert "video.list" not in tt.scopes()
    db.set_setting("tiktok_metrics", True)
    assert "video.list" in tt.scopes()


@respx.mock
async def test_tiktok_short_link_is_followed(tt):
    respx.get("https://vm.tiktok.com/ZMabc/").mock(return_value=httpx.Response(
        301, headers={"Location": "https://www.tiktok.com/@juanma/video/7350000000000000009"}))
    respx.get("https://www.tiktok.com/@juanma/video/7350000000000000009").mock(return_value=httpx.Response(200))
    assert await tt.resolve_link("https://vm.tiktok.com/ZMabc/") == "7350000000000000009"
    with pytest.raises(PlatformError, match="No reconozco"):
        await tt.resolve_link("https://example.com/hola")


# --- servicio y base ---
class StubPlatform:
    label = "Stub"

    def __init__(self, result):
        self.result = result

    async def fetch_metrics(self, job):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_refresh_keeps_previous_numbers_on_error(db, video):
    post = make_post(db, video)
    job_id = db.create_job(post["id"], "youtube", st.PUBLICADO, "x")
    db.update_job(job_id, external_id="V1")
    stub = StubPlatform(Metrics(views=5, likes=1, comments=0))
    pub = Publisher(db, {"youtube": stub})
    job = await pub.refresh_metrics(job_id)
    assert job["metrics"]["views"] == 5 and job["metrics"]["error"] is None and job["metrics_at"]
    stub.result = PlatformError("YouTube: se cayó")
    job = await pub.refresh_metrics(job_id)
    assert job["metrics"]["views"] == 5 and job["metrics"]["error"] == "YouTube: se cayó"


async def test_refresh_rejects_unpublished_and_unlinked(db, video):
    post = make_post(db, video)
    yt_job = db.create_job(post["id"], "youtube", st.ERROR, "x")
    tt_job = db.create_job(post["id"], "tiktok", st.BORRADOR_ENVIADO, "x")
    db.update_job(tt_job, external_id="PUBLISH1")
    pub = Publisher(db, {"youtube": StubPlatform(None), "tiktok": StubPlatform(None)})
    with pytest.raises(ValueError, match="publicadas"):
        await pub.refresh_metrics(yt_job)
    with pytest.raises(ValueError, match="no encuentro"):
        await pub.refresh_metrics(tt_job)
    assert await pub.refresh_post_metrics(post["id"])  # no falla: simplemente no hay nada para refrescar


@respx.mock
async def test_link_tiktok_draft_marks_published_and_fetches(tt, db, video):
    post = make_post(db, video)
    job_id = db.create_job(post["id"], "tiktok", st.BORRADOR_ENVIADO, "x")
    respx.post(f"{TT_API}/video/query/").mock(return_value=httpx.Response(200, json={
        "data": {"videos": [{"id": "7350000000000000001", "view_count": 77, "like_count": 7,
                             "comment_count": 1, "share_count": 0}]}, **OK}))
    pub = Publisher(db, {"tiktok": tt})
    link = "https://www.tiktok.com/@juanma/video/7350000000000000001"
    job = await pub.link_tiktok(job_id, link)
    assert job["status"] == st.PUBLICADO and job["metrics_id"] == "7350000000000000001"
    assert job["url"] == link and job["metrics"]["views"] == 77


def test_migration_adds_columns_to_old_db(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, post_id INTEGER, platform TEXT, status TEXT)")
    con.commit(); con.close()
    d = Database(path)
    cols = {r["name"] for r in d.all("PRAGMA table_info(jobs)")}
    assert {"metrics", "metrics_at", "metrics_id"} <= cols
    d.close()
