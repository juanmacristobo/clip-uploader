"""Vincular solo los borradores de TikTok con el video que publicaste desde el celular.

Cómo funciona, paso a paso:
1. Un **borrador** de TikTok no tiene id de video: TikTok recién le da uno cuando lo publicás desde la app.
2. Con el permiso `video.list`, la app le pide a TikTok tus videos públicos más recientes
   (`/v2/video/list/`), cada uno con su descripción, su fecha y su duración.
3. Para cada borrador pendiente busca el video cuya descripción se parezca al texto que mandaste.
   TikTok a veces recorta el texto, cambia espacios o agrega/quita hashtags, así que primero se
   **normaliza** (minúsculas, sin tildes, sin emojis ni signos, sin `#`) y después se compara
   con un puntaje de parecido de 0 a 1.
4. Filtros para no equivocarse: el video tiene que ser posterior al envío del borrador, durar
   lo mismo que el clip (si se sabe) y no estar ya vinculado a otro trabajo.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

MIN_SCORE = 0.8                  # parecido mínimo para vincular
TIE_MARGIN = 0.03                # puntajes así de cerca se consideran empate → gana el video más viejo
CLOCK_SKEW = timedelta(minutes=5)  # tolerancia entre el reloj de la PC y el de TikTok
MAX_DURATION_DIFF = 3            # segundos de diferencia aceptados entre el clip y el video
MIN_PREFIX = 20                  # largo mínimo para aceptar "TikTok recortó el texto"

HASHTAG_RE = re.compile(r"[#＃]\w+")
MENTION_RE = re.compile(r"@[\w.]+")


def _plain(text: str) -> str:
    """Minúsculas, sin tildes, solo letras y números separados por un espacio."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w]+", " ", text).replace("_", " ")
    return " ".join(text.split())


def normalize(text: str) -> tuple[str, str]:
    """Devuelve (texto completo normalizado, texto sin hashtags ni menciones normalizado)."""
    text = text or ""
    body = MENTION_RE.sub(" ", HASHTAG_RE.sub(" ", text))
    return _plain(text), _plain(body)


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    short, long_ = sorted((a, b), key=len)
    if len(short) >= MIN_PREFIX and long_.startswith(short):
        return 0.95  # TikTok (o vos) recortó el final
    return SequenceMatcher(None, a, b).ratio()


def similarity(sent: str, found: str) -> float:
    """Qué tanto se parece la descripción de TikTok al texto que mandaste (0 a 1).

    Si los dos tienen frase (además de hashtags), manda la frase: así dos clips con los mismos
    hashtags pero distinta frase no se confunden. Si alguno es solo hashtags, se compara todo.
    """
    full_a, body_a = normalize(sent)
    full_b, body_b = normalize(found)
    if body_a and body_b:
        return _ratio(body_a, body_b)
    return _ratio(full_a, full_b)


@dataclass
class Candidate:
    video_id: str
    description: str
    created: datetime
    duration: float | None = None
    url: str | None = None


def video_candidate(v: dict) -> Candidate | None:
    """Convierte un video de /v2/video/list/ (create_time en segundos Unix UTC)."""
    if not v.get("id") or not v.get("create_time"):
        return None
    try:
        created = datetime.fromtimestamp(int(v["create_time"]), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None
    duration = v.get("duration")
    return Candidate(
        video_id=str(v["id"]),
        description=v.get("video_description") or v.get("title") or "",
        created=created,
        duration=float(duration) if isinstance(duration, (int, float)) else None,
        url=v.get("share_url"),
    )


@dataclass
class Pending:
    job_id: int
    text: str
    sent_at: datetime            # cuándo se mandó el borrador (finished_at del trabajo)
    duration: float | None = None


def match(pending: list[Pending], videos: list[Candidate], taken: set[str] | None = None
          ) -> dict[int, Candidate]:
    """Empareja borradores con videos. Devuelve {job_id: video}.

    Los borradores se procesan del más viejo al más nuevo, y cada video se usa una sola vez.
    """
    taken = set(taken or ())
    result: dict[int, Candidate] = {}
    for p in sorted(pending, key=lambda p: p.sent_at):
        if not normalize(p.text)[0]:
            continue  # sin texto no hay con qué comparar: queda para vincular a mano
        scored = []
        for v in videos:
            if v.video_id in taken or v.created < p.sent_at - CLOCK_SKEW:
                continue
            if p.duration and v.duration and abs(p.duration - v.duration) > MAX_DURATION_DIFF:
                continue
            score = similarity(p.text, v.description)
            if score >= MIN_SCORE:
                scored.append((score, v))
        if not scored:
            continue
        best = max(s for s, _ in scored)
        chosen = min((v for s, v in scored if s >= best - TIE_MARGIN), key=lambda v: v.created)
        result[p.job_id] = chosen
        taken.add(chosen.video_id)
    return result
