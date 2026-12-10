"""Validación del video con ffprobe y reglas de cada red.

Paso a paso:
1. `probe_file` ejecuta ffprobe y devuelve su JSON crudo.
2. `summarize` convierte ese JSON en un resumen simple (duración, ancho, alto, códecs, fps, tamaño).
3. `check_platforms` aplica las reglas de cada red al resumen y devuelve, por red,
   si el video pasa (`ok`), los errores (bloquean) y los avisos (no bloquean).
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

MB = 1024 * 1024

IG_MAX_BYTES = 300 * MB
IG_MIN_SECONDS = 3
IG_MAX_SECONDS = 15 * 60
SHORTS_MAX_SECONDS = 180
TIKTOK_DEFAULT_MAX_SECONDS = 600


@dataclass
class VideoInfo:
    container: str
    video_codec: str | None
    audio_codec: str | None
    width: int
    height: int
    fps: float
    duration: float
    size_bytes: int

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 0.0

    @property
    def is_vertical_9_16(self) -> bool:
        return self.height > 0 and abs(self.aspect - 9 / 16) < 0.02

    @property
    def is_vertical_or_square(self) -> bool:
        return self.height >= self.width > 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["aspect"] = round(self.aspect, 4)
        return d


class ProbeError(Exception):
    pass


def probe_file(path: Path, ffprobe: str = "ffprobe") -> dict:
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=60,
        )
    except FileNotFoundError as exc:
        raise ProbeError(
            "No encontré ffprobe. Instalá FFmpeg (tarea T4) o poné la ruta en FFPROBE_PATH del .env."
        ) from exc
    if result.returncode != 0:
        raise ProbeError(f"ffprobe no pudo leer el archivo: {result.stderr.strip()[:300]}")
    return json.loads(result.stdout)


def _fps(rate: str | None) -> float:
    if not rate or rate in ("0/0", "0"):
        return 0.0
    if "/" in rate:
        num, den = rate.split("/", 1)
        return float(num) / float(den) if float(den) else 0.0
    return float(rate)


def _rotation(stream: dict) -> int:
    tags = stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(float(tags["rotate"]))
        except ValueError:
            pass
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                return int(float(sd["rotation"]))
            except (TypeError, ValueError):
                pass
    return 0


def summarize(probe: dict, size_bytes: int | None = None) -> VideoInfo:
    streams = probe.get("streams") or []
    fmt = probe.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    width = int(video.get("width", 0)) if video else 0
    height = int(video.get("height", 0)) if video else 0
    if video and abs(_rotation(video)) % 180 == 90:
        width, height = height, width  # video de celular guardado "acostado" con metadato de rotación
    duration = float(fmt.get("duration") or (video or {}).get("duration") or 0)
    size = size_bytes if size_bytes is not None else int(fmt.get("size") or 0)
    fps = _fps((video or {}).get("avg_frame_rate")) or _fps((video or {}).get("r_frame_rate"))
    return VideoInfo(
        container=fmt.get("format_name", ""),
        video_codec=(video or {}).get("codec_name"),
        audio_codec=(audio or {}).get("codec_name"),
        width=width, height=height, fps=round(fps, 3), duration=duration, size_bytes=size,
    )


def _container_is(info: VideoInfo, *names: str) -> bool:
    parts = set(info.container.split(","))
    return any(n in parts for n in names)


def _result(errors: list[str], warnings: list[str]) -> dict:
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def check_instagram(info: VideoInfo) -> dict:
    errors, warnings = [], []
    if not _container_is(info, "mp4", "mov"):
        errors.append(f"Formato '{info.container}' no soportado: Instagram pide MP4 o MOV.")
    if info.video_codec not in ("h264", "hevc"):
        errors.append(f"Códec de video '{info.video_codec}' no soportado: Instagram pide H.264 o HEVC.")
    if info.audio_codec and info.audio_codec != "aac":
        errors.append(f"Códec de audio '{info.audio_codec}' no soportado: Instagram pide AAC.")
    if info.fps and not (23 <= info.fps <= 60):
        errors.append(f"{info.fps:g} fps fuera de rango: Instagram pide entre 23 y 60 fps.")
    if info.width > 1920:
        errors.append(f"Ancho de {info.width} px: Instagram acepta hasta 1920 px.")
    if info.duration < IG_MIN_SECONDS:
        errors.append("Dura menos de 3 segundos: Instagram pide al menos 3 s.")
    if info.duration > IG_MAX_SECONDS:
        errors.append("Dura más de 15 minutos: es el máximo de un Reel.")
    if info.size_bytes > IG_MAX_BYTES:
        errors.append(f"Pesa {info.size_bytes / MB:.0f} MB: Instagram acepta hasta 300 MB.")
    if not info.is_vertical_9_16:
        warnings.append("No es 9:16: el Reel se va a ver con bordes o recortado.")
    return _result(errors, warnings)


def check_youtube(info: VideoInfo) -> dict:
    errors, warnings = [], []
    if not info.video_codec:
        errors.append("El archivo no tiene pista de video.")
    if not info.is_vertical_or_square:
        errors.append("Es horizontal: para que sea un Short tiene que ser vertical o cuadrado.")
    if info.duration > SHORTS_MAX_SECONDS:
        errors.append("Dura más de 3 minutos: un Short puede durar hasta 3 minutos.")
    if info.is_vertical_or_square and not info.is_vertical_9_16:
        warnings.append("No es 9:16: igual cuenta como Short, pero se verá con bordes.")
    return _result(errors, warnings)


def check_tiktok(info: VideoInfo, max_seconds: int | None = None) -> dict:
    errors, warnings = [], []
    limit = max_seconds or TIKTOK_DEFAULT_MAX_SECONDS
    if not _container_is(info, "mp4", "mov", "webm"):
        errors.append(f"Formato '{info.container}' no soportado: TikTok pide MP4 (o MOV/WebM).")
    if info.video_codec not in ("h264", "hevc", "vp8", "vp9"):
        errors.append(f"Códec de video '{info.video_codec}' no soportado: TikTok pide H.264.")
    elif info.video_codec != "h264":
        warnings.append("TikTok recomienda H.264.")
    if info.duration > limit:
        errors.append(f"Dura más de {limit // 60} min: es el máximo de tu cuenta de TikTok.")
    if info.duration < 3:
        errors.append("Dura menos de 3 segundos.")
    if not info.is_vertical_9_16:
        warnings.append("No es 9:16: en TikTok se verá con bordes.")
    return _result(errors, warnings)


def check_platforms(info: VideoInfo, tiktok_max_seconds: int | None = None) -> dict:
    return {
        "instagram": check_instagram(info),
        "youtube": check_youtube(info),
        "tiktok": check_tiktok(info, tiktok_max_seconds),
    }


def validate_file(path: Path, ffprobe: str = "ffprobe", tiktok_max_seconds: int | None = None) -> dict:
    probe = probe_file(path, ffprobe)
    info = summarize(probe, size_bytes=path.stat().st_size)
    return {"info": info.to_dict(), "platforms": check_platforms(info, tiktok_max_seconds)}
