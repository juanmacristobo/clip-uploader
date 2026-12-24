from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.db import Database
from app.platforms.base import Metrics, Platform, PlatformError, PublishResult


async def no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data", env_file=tmp_path / ".env",
        instagram_app_id="ig-id", instagram_app_secret="ig-secret", instagram_config_id="cfg",
        google_client_id="g-id", google_client_secret="g-secret",
        tiktok_client_key="tt-key", tiktok_client_secret="tt-secret",
    )
    s.uploads_dir.mkdir(parents=True, exist_ok=True)
    return s


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.db_path)
    yield d
    d.close()


@pytest.fixture
def video(settings: Settings) -> Path:
    p = settings.uploads_dir / "clip.mp4"
    p.write_bytes(b"\x00\x01video" * 1000)  # 7000 bytes
    return p


@pytest.fixture
async def http():
    async with httpx.AsyncClient() as client:
        yield client


def make_post(db: Database, video: Path, scheduled_at: str | None = None) -> dict:
    post_id = db.create_post(video.name, str(video), "Hola mundo\nsegunda línea", scheduled_at,
                             {"info": {"duration": 30}})
    return db.get_post(post_id)


class FakePlatform(Platform):
    """Plataforma de mentira para probar la lógica de publicación sin APIs."""

    def __init__(self, name: str, db: Database, settings: Settings, fail: bool = False):
        super().__init__(settings, db)
        self.name = name
        self.label = name.capitalize()
        self.fail = fail
        self.calls: list[int] = []

    async def publish(self, job, post, on_status):
        self.calls.append(job["id"])
        await on_status("procesando")
        if self.fail:
            raise PlatformError(f"{self.label}: falló a propósito")
        return PublishResult("publicado", url=f"https://example.com/{self.name}/{job['id']}",
                             external_id=f"{self.name}-{job['id']}")

    async def fetch_metrics(self, job):
        return Metrics(views=100, likes=10, comments=1)


@pytest.fixture
def fake_platforms(db, settings):
    return {n: FakePlatform(n, db, settings) for n in ("instagram", "youtube", "tiktok")}
