from datetime import timedelta

from app.db import iso, now_utc
from app.scheduler import Scheduler
from app.service import Publisher
from tests.conftest import FakePlatform

TARGETS = {"instagram": {"text": "a"}, "youtube": {"text": "b", "title": "t"}, "tiktok": {"text": "c"}}


def new_post(pub, video, when=None):
    return pub.create_post(path=str(video), filename=video.name, base_text="x", validation={},
                           targets=TARGETS, scheduled_at=when)


async def test_publish_now_runs_all(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video)
    pub.start_pending(post_id)
    await pub.wait_all()
    jobs = db.jobs_for_post(post_id)
    assert [j["status"] for j in jobs] == ["publicado"] * 3
    assert all(j["url"] for j in jobs)


async def test_scheduled_youtube_goes_now_others_wait(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video, now_utc() + timedelta(hours=1))
    started = pub.start_pending(post_id)
    await pub.wait_all()
    by = {j["platform"]: j for j in db.jobs_for_post(post_id)}
    assert len(started) == 1 and by["youtube"]["status"] == "publicado"
    assert by["instagram"]["status"] == by["tiktok"]["status"] == "programado"
    assert pub.run_due() == []  # todavía no es la hora


async def test_overdue_job_runs_on_startup_and_is_marked_late(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video, now_utc() + timedelta(hours=1))
    # simulamos que la app estuvo apagada y la hora pasó hace 30 minutos
    for j in db.jobs_for_post(post_id):
        if j["status"] == "programado":
            db.update_job(j["id"], scheduled_at=iso(now_utc() - timedelta(minutes=30)))
    Scheduler(pub).startup()
    await pub.wait_all()
    by = {j["platform"]: j for j in db.jobs_for_post(post_id)}
    assert by["instagram"]["status"] == "publicado" and by["instagram"]["late"] == 1
    assert by["tiktok"]["late"] == 1


async def test_on_time_job_not_marked_late(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video, now_utc() + timedelta(hours=1))
    for j in db.jobs_for_post(post_id):
        if j["status"] == "programado":
            db.update_job(j["id"], scheduled_at=iso(now_utc() - timedelta(seconds=10)))
    pub.run_due()
    await pub.wait_all()
    assert all(j["late"] == 0 for j in db.jobs_for_post(post_id))


async def test_cancelled_job_does_not_run(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video, now_utc() + timedelta(hours=1))
    ig = next(j for j in db.jobs_for_post(post_id) if j["platform"] == "instagram")
    pub.cancel(ig["id"])
    db.update_job(ig["id"], scheduled_at=iso(now_utc() - timedelta(minutes=5)))
    pub.run_due()
    await pub.wait_all()
    assert db.get_job(ig["id"])["status"] == "cancelado"
    assert fake_platforms["instagram"].calls == []


async def test_reschedule(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video, now_utc() + timedelta(hours=1))
    tt = next(j for j in db.jobs_for_post(post_id) if j["platform"] == "tiktok")
    new_when = now_utc() + timedelta(hours=5)
    pub.reschedule(tt["id"], new_when)
    assert db.get_job(tt["id"])["scheduled_at"] == iso(new_when)


async def test_retry_only_failed_jobs(db, video, settings, fake_platforms):
    fake_platforms["tiktok"] = FakePlatform("tiktok", db, settings, fail=True)
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video)
    pub.start_pending(post_id)
    await pub.wait_all()
    by = {j["platform"]: j for j in db.jobs_for_post(post_id)}
    assert by["tiktok"]["status"] == "error" and "falló a propósito" in by["tiktok"]["error"]
    assert by["instagram"]["status"] == "publicado"

    fake_platforms["tiktok"].fail = False  # p. ej. reconectaste la cuenta
    retried = pub.retry(post_id)
    await pub.wait_all()
    assert retried == [by["tiktok"]["id"]]
    assert len(fake_platforms["instagram"].calls) == 1  # no se republica
    assert len(fake_platforms["youtube"].calls) == 1
    assert len(fake_platforms["tiktok"].calls) == 2
    assert db.get_job(by["tiktok"]["id"])["status"] == "publicado"
    assert db.get_job(by["tiktok"]["id"])["error"] is None


async def test_unexpected_exception_becomes_error(db, video, fake_platforms):
    async def boom(job, post, on_status):
        raise RuntimeError("se rompió")
    fake_platforms["instagram"].publish = boom
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video)
    pub.start_pending(post_id)
    await pub.wait_all()
    ig = next(j for j in db.jobs_for_post(post_id) if j["platform"] == "instagram")
    assert ig["status"] == "error" and "se rompió" in ig["error"]


async def test_interrupted_jobs_become_errors(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video)
    job = db.jobs_for_post(post_id)[0]
    db.update_job(job["id"], status="subiendo")
    assert pub.recover_interrupted() == [job["id"]]
    assert db.get_job(job["id"])["status"] == "error"


async def test_job_cannot_run_twice(db, video, fake_platforms):
    pub = Publisher(db, fake_platforms)
    post_id = new_post(pub, video)
    job = db.jobs_for_post(post_id)[0]
    await pub.run_job(job["id"])
    await pub.run_job(job["id"])
    assert len(fake_platforms[job["platform"]].calls) == 1


async def test_delete_upload_when_all_done(db, video, fake_platforms):
    db.set_setting("delete_uploads_when_done", True)
    pub = Publisher(db, fake_platforms)
    pub.start_pending(new_post(pub, video))
    await pub.wait_all()
    assert not video.exists()
