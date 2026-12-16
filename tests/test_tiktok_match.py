"""Vinculación automática de borradores de TikTok: comparación de descripciones y búsqueda en /video/list."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from app import db as st
from app.db import iso, now_utc
from app.platforms.tiktok import API as TT_API
from app.platforms.tiktok import TikTok
from app.service import Publisher
from app.tiktok_match import Candidate, Pending, match, normalize, similarity
from tests.conftest import make_post, no_sleep

OK = {"error": {"code": "ok", "message": "", "log_id": "L"}}
T0 = datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)
TEXT = "QUE PIBE MENTIROSO JAJAJA 😂\n\n#fortnite #clips #streamer #argentina #livehighlights"


def cand(vid, desc, minutes=10, duration=None):
    return Candidate(video_id=vid, description=desc, created=T0 + timedelta(minutes=minutes), duration=duration)


# --- comparar textos ---
def test_normalize_ignores_case_accents_emojis_and_hashtags():
    full, body = normalize("¡Qué  JUGADA! 🔥 #Fortnite @amigo")
    assert full == "que jugada fortnite amigo"
    assert body == "que jugada"


def test_same_text_with_tiktok_changes_still_matches():
    assert similarity(TEXT, TEXT) == 1.0
    # TikTok junta espacios, saca el emoji y quita un hashtag
    assert similarity(TEXT, "que pibe mentiroso jajaja #fortnite #clips #streamer #argentina") >= 0.95
    # texto recortado
    assert similarity("Esta es una frase bastante larga para que la recorten al final", "Esta es una frase bastante larga para") >= 0.9


def test_same_hashtags_but_other_phrase_does_not_match():
    other = "NO LO PUEDO CREER #fortnite #clips #streamer #argentina #livehighlights"
    assert similarity(TEXT, other) < 0.8


# --- emparejar ---
def test_match_picks_video_after_draft_and_skips_taken():
    p = Pending(job_id=1, text=TEXT, sent_at=T0)
    videos = [cand("old", TEXT, minutes=-60), cand("taken", TEXT, minutes=5), cand("ok", TEXT, minutes=30)]
    assert match([p], videos, taken={"taken"})[1].video_id == "ok"


def test_match_rejects_different_duration():
    p = Pending(job_id=1, text=TEXT, sent_at=T0, duration=30)
    assert match([p], [cand("v", TEXT, duration=58)]) == {}
    assert match([p], [cand("v", TEXT, duration=31)])[1].video_id == "v"


def test_two_drafts_same_text_get_one_video_each_in_order():
    a = Pending(job_id=1, text=TEXT, sent_at=T0)
    b = Pending(job_id=2, text=TEXT, sent_at=T0 + timedelta(minutes=1))
    m = match([b, a], [cand("second", TEXT, minutes=40), cand("first", TEXT, minutes=20)])
    assert m[1].video_id == "first" and m[2].video_id == "second"


def test_empty_text_is_never_matched():
    assert match([Pending(job_id=1, text="", sent_at=T0)], [cand("v", "")]) == {}


# --- con la API de TikTok (simulada) ---
@pytest.fixture
def tt(settings, db, http):
    db.set_setting("tiktok_metrics", True)
    db.save_account("tiktok", access_token="TT", refresh_token="R", account_name="dulapipass",
                    expires_at=iso(now_utc() + timedelta(hours=5)),
                    extra={"scope": "user.info.basic,video.upload,video.list"})
    return TikTok(settings, db, http, sleep=no_sleep)


def draft(db, video, text=TEXT, minutes_ago=30):
    post = make_post(db, video)  # el clip dura 30 s
    job_id = db.create_job(post["id"], "tiktok", st.BORRADOR_ENVIADO, text)
    db.update_job(job_id, external_id="PUBLISH1", finished_at=iso(now_utc() - timedelta(minutes=minutes_ago)))
    return post, job_id


def list_response(*videos, has_more=False):
    return httpx.Response(200, json={"data": {"videos": list(videos), "cursor": 1, "has_more": has_more}, **OK})


def tt_video(vid, desc, minutes_ago=5, duration=30):
    return {"id": vid, "video_description": desc, "duration": duration,
            "create_time": int((now_utc() - timedelta(minutes=minutes_ago)).timestamp()),
            "share_url": f"https://www.tiktok.com/@dulapipass/video/{vid}"}


@respx.mock
async def test_refresh_button_links_published_draft_and_fetches_metrics(tt, db, video):
    post, job_id = draft(db, video)
    lst = respx.post(f"{TT_API}/video/list/").mock(return_value=list_response(
        tt_video("7350000000000000009", "otra cosa #fortnite"),
        tt_video("7350000000000000001", "QUE PIBE MENTIROSO JAJAJA #fortnite #clips #streamer #argentina"),
    ))
    respx.post(f"{TT_API}/video/query/").mock(return_value=httpx.Response(200, json={
        "data": {"videos": [{"id": "7350000000000000001", "view_count": 1234, "like_count": 99,
                             "comment_count": 5, "share_count": 2}]}, **OK}))
    res = await Publisher(db, {"tiktok": tt}).refresh_post_metrics(post["id"])
    assert res["tiktok"] is None
    job = db.get_job(job_id)
    assert job["status"] == st.PUBLICADO and job["metrics_id"] == "7350000000000000001"
    assert job["url"].endswith("/video/7350000000000000001") and job["metrics"]["views"] == 1234
    req = lst.calls[0].request
    assert "create_time" in req.url.params["fields"] and json.loads(req.content)["max_count"] == 20


@respx.mock
async def test_refresh_button_says_when_not_published_yet(tt, db, video):
    post, job_id = draft(db, video)
    respx.post(f"{TT_API}/video/list/").mock(return_value=list_response(tt_video("1", "otro video distinto")))
    res = await Publisher(db, {"tiktok": tt}).refresh_post_metrics(post["id"])
    assert "no encuentro" in res["tiktok"]
    assert db.get_job(job_id)["status"] == st.BORRADOR_ENVIADO


@respx.mock
async def test_job_refresh_also_searches(tt, db, video):
    _, job_id = draft(db, video)
    respx.post(f"{TT_API}/video/list/").mock(return_value=list_response(tt_video("77777777777", TEXT)))
    respx.post(f"{TT_API}/video/query/").mock(return_value=httpx.Response(200, json={
        "data": {"videos": [{"id": "77777777777", "view_count": 3}]}, **OK}))
    job = await Publisher(db, {"tiktok": tt}).refresh_metrics(job_id)
    assert job["metrics_id"] == "77777777777" and job["metrics"]["views"] == 3


@respx.mock
async def test_without_metrics_setting_explains_instead_of_calling(tt, db, video):
    db.set_setting("tiktok_metrics", False)
    post, _ = draft(db, video)
    route = respx.post(f"{TT_API}/video/list/")
    res = await Publisher(db, {"tiktok": tt}).refresh_post_metrics(post["id"])
    assert "Métricas de TikTok" in res["tiktok"] and not route.called


@respx.mock
async def test_list_videos_pages_back_until_since(tt):
    since = now_utc() - timedelta(hours=2)
    route = respx.post(f"{TT_API}/video/list/").mock(side_effect=[
        list_response(tt_video("1", "a", minutes_ago=10), has_more=True),
        list_response(tt_video("2", "b", minutes_ago=200), has_more=True),
        list_response(tt_video("3", "c", minutes_ago=400)),
    ])
    videos = await tt.list_videos(since)
    assert [v["id"] for v in videos] == ["1", "2"] and route.call_count == 2
