"""Lee el texto que Clip Maker deja al lado de cada short: mismo nombre que el video, terminado en .json."""
from __future__ import annotations

import json
from pathlib import Path

MAX_BYTES = 64 * 1024


def read_clip_text(video: Path) -> dict | None:
    """Devuelve {"title", "text"} o None. Si el archivo falta o está mal, el clip se usa igual, sin texto."""
    file = video.with_suffix(".json")
    try:
        if not file.is_file() or file.stat().st_size > MAX_BYTES:
            return None
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("app") != "clip-maker":
        return None
    title, description = (data[k].strip() if isinstance(data.get(k), str) else "" for k in ("title", "description"))
    tags = data.get("hashtags") if isinstance(data.get("hashtags"), list) else []
    hashtags = " ".join("#" + t.strip().lstrip("#") for t in tags if isinstance(t, str) and t.strip(" #"))
    text = "\n\n".join(x for x in (description or title, hashtags) if x)
    return {"title": title[:100], "text": text[:2200]} if text else None
