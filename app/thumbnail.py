"""Miniatura de YouTube: sacar un cuadro (frame) del clip con ffmpeg, o revisar una imagen subida.

Paso a paso:
- **Vista previa:** `extract_frame(..., max_height=480)` devuelve un JPEG chico del segundo elegido,
  para mostrarlo al mover el slider sin tardar.
- **Al publicar:** `extract_frame(..., out=archivo)` guarda el cuadro en tamaño completo
  (1080×1920 en un clip vertical). Ese archivo es el que después se manda a YouTube con thumbnails.set.
- **Imagen propia:** `check_image` confirma que sea JPG o PNG de verdad (mirando los primeros bytes)
  y que no pase el límite de YouTube.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

MAX_IMAGE_BYTES = 50 * 1024 * 1024  # límite de thumbnails.set (50 MB)
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class ThumbnailError(Exception):
    pass


def extract_frame(video: Path, seconds: float, ffmpeg: str = "ffmpeg",
                  max_height: int | None = None, out: Path | None = None) -> bytes:
    """Devuelve el cuadro del segundo `seconds` como JPEG. Si se pasa `out`, además lo guarda ahí."""
    seconds = max(0.0, float(seconds))
    # -ss antes de -i = salto rápido al cuadro más cercano; -frames:v 1 = un solo cuadro
    cmd = [ffmpeg, "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video), "-frames:v", "1"]
    if max_height:
        cmd += ["-vf", f"scale=-2:'min({max_height},ih)'"]
    cmd += ["-q:v", "2", "-f", "image2", "-c:v", "mjpeg", "pipe:1"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=60)
    except FileNotFoundError as exc:
        raise ThumbnailError(
            "No encontré ffmpeg. Instalá FFmpeg (tarea T4) o poné la ruta en FFMPEG_PATH del .env.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ThumbnailError("ffmpeg tardó demasiado en sacar el cuadro.") from exc
    if result.returncode != 0 or not result.stdout.startswith(JPEG_MAGIC):
        msg = result.stderr.decode(errors="replace").strip()[:300]
        raise ThumbnailError(f"No pude sacar el cuadro del segundo {seconds:.1f}. {msg}".strip())
    if out:
        out.write_bytes(result.stdout)
    return result.stdout


def image_kind(head: bytes) -> str | None:
    """'jpg', 'png' o None según los primeros bytes del archivo."""
    if head.startswith(JPEG_MAGIC):
        return "jpg"
    if head.startswith(PNG_MAGIC):
        return "png"
    return None


def content_type(path: Path) -> str:
    with open(path, "rb") as fh:
        kind = image_kind(fh.read(8))
    return "image/png" if kind == "png" else "image/jpeg"
