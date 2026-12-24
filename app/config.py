"""Configuración: lee el archivo .env y define rutas y constantes."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    port: int = 8000
    env_file: Path = field(default_factory=lambda: ROOT / ".env")
    data_dir: Path = field(default_factory=lambda: ROOT / "data")
    instagram_app_id: str = ""
    instagram_app_secret: str = ""
    instagram_redirect_uri: str = ""
    instagram_config_id: str = ""
    instagram_user_id: str = ""
    instagram_upload: str = "resumable"  # resumable | tunnel (plan B)
    instagram_graph_version: str = "v24.0"
    google_client_id: str = ""
    google_client_secret: str = ""
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    cloudflared_path: str = "cloudflared"
    ffprobe_path: str = "ffprobe"
    ffmpeg_path: str = "ffmpeg"
    watch_folder: str = ""  # carpeta vigilada por defecto (WATCH_FOLDER); se puede cambiar en Ajustes

    @property
    def base_url(self) -> str:
        return f"http://localhost:{self.port}"

    def redirect_uri(self, platform: str) -> str:
        if platform == "instagram" and self.instagram_redirect_uri:
            return self.instagram_redirect_uri
        return f"{self.base_url}/auth/{platform}/callback"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def manual_dir(self) -> Path:
        return self.data_dir / "para-tiktok"

    def missing_credentials(self, platform: str) -> list[str]:
        keys = {
            "instagram": ["INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET", "INSTAGRAM_CONFIG_ID"],
            "youtube": ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
            "tiktok": ["TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"],
        }[platform]
        return [k for k in keys if not getattr(self, k.lower(), "")]


def default_watch_folder() -> str:
    """D:\\videitos\\clips\\editados si existe; si no, Videos\\Clips del usuario."""
    preferred = Path(r"D:\videitos\clips\editados")
    if preferred.is_dir():
        return str(preferred)
    return str(Path.home() / "Videos" / "Clips")


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    env = os.environ.get
    return Settings(
        port=int(env("PORT", "8000")),
        data_dir=Path(env("DATA_DIR", str(ROOT / "data"))),
        instagram_app_id=env("INSTAGRAM_APP_ID", "").strip(),
        instagram_app_secret=env("INSTAGRAM_APP_SECRET", "").strip(),
        instagram_redirect_uri=env("INSTAGRAM_REDIRECT_URI", "").strip(),
        instagram_config_id=env("INSTAGRAM_CONFIG_ID", "").strip(),
        instagram_user_id=env("INSTAGRAM_USER_ID", "").strip(),
        instagram_upload=(env("INSTAGRAM_UPLOAD", "").strip().lower() or "resumable"),
        instagram_graph_version=env("INSTAGRAM_GRAPH_VERSION", "v24.0").strip(),
        google_client_id=env("GOOGLE_CLIENT_ID", "").strip(),
        google_client_secret=env("GOOGLE_CLIENT_SECRET", "").strip(),
        tiktok_client_key=env("TIKTOK_CLIENT_KEY", "").strip(),
        tiktok_client_secret=env("TIKTOK_CLIENT_SECRET", "").strip(),
        cloudflared_path=env("CLOUDFLARED_PATH", "").strip() or "cloudflared",
        ffprobe_path=env("FFPROBE_PATH", "").strip() or "ffprobe",
        ffmpeg_path=env("FFMPEG_PATH", "").strip() or _ffmpeg_next_to(env("FFPROBE_PATH", "").strip()),
        watch_folder=env("WATCH_FOLDER", "").strip() or default_watch_folder(),
    )


def _ffmpeg_next_to(ffprobe_path: str) -> str:
    """Si pusiste la ruta de ffprobe, ffmpeg suele estar en la misma carpeta (FFmpeg trae los dos)."""
    if ffprobe_path:
        p = Path(ffprobe_path)
        candidate = p.with_name(p.name.replace("ffprobe", "ffmpeg"))
        if candidate != p and candidate.exists():
            return str(candidate)
    return "ffmpeg"
