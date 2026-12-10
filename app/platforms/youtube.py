"""YouTube (Shorts) con YouTube Data API v3 y subida "resumable" (en partes, reanudable).

Flujo (paso a paso):
1. POST a /upload/youtube/v3/videos?uploadType=resumable con el título, la descripción y la visibilidad.
   YouTube responde con una dirección de subida (header Location).
2. PUT del archivo a esa dirección, en partes de 8 MB. Mientras falta, YouTube responde 308;
   al terminar responde 200/201 con el id del video.
3. Métricas: `videos.list?part=statistics` con el permiso youtube.readonly (ya se pide al conectar).
4. Si la publicación está programada, se manda privacyStatus=private + publishAt: YouTube la hace
   pública sola a esa hora (programación nativa), aunque la app esté apagada.
4. Si elegiste miniatura: se espera a que YouTube termine de procesar el video
   (processingDetails.processingStatus = succeeded; la doc de thumbnails.set lo pide para Shorts)
   y se manda la imagen con thumbnails.set. Si eso falla, el video igual queda publicado y
   el motivo se ve en la nota del trabajo (por ejemplo: canal sin verificar).
"""
from __future__ import annotations

import logging
import mimetypes
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

import httpx

from app import db as states
from app.db import now_utc, parse_iso
from app.platforms.base import (Metrics, Platform, PlatformError, PublishResult, StatusCallback,
                                api_error_message, to_int)
from app.thumbnail import content_type

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
PROCESSING_POLL_SECONDS = 10
PROCESSING_MAX_WAIT = 15 * 60  # si YouTube tarda más, se intenta poner la miniatura igual
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
CHUNK_SIZE = 8 * 1024 * 1024  # múltiplo de 256 KB, como pide YouTube
TITLE_MAX = 100
DESCRIPTION_MAX = 5000


def clean_text(text: str) -> str:
    # YouTube rechaza los caracteres < y > en título y descripción
    return text.replace("<", "‹").replace(">", "›")


def build_metadata(job: dict, post: dict, add_shorts_tag: bool) -> dict:
    title = clean_text((job.get("title") or "").strip())[:TITLE_MAX]
    if not title:
        first_line = (job.get("text") or post.get("base_text") or "").strip().splitlines()
        title = clean_text(first_line[0] if first_line else post.get("filename", "Short"))[:TITLE_MAX]
    description = clean_text(job.get("text") or "")
    if add_shorts_tag and "#shorts" not in (title + " " + description).lower():
        description = (description + "\n\n#Shorts").strip()
    description = description[:DESCRIPTION_MAX]
    privacy = job.get("privacy") or "public"
    status: dict = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    scheduled = parse_iso(post.get("scheduled_at"))
    if scheduled and scheduled > now_utc() + timedelta(minutes=1):
        status["privacyStatus"] = "private"
        status["publishAt"] = scheduled.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {
        "snippet": {"title": title, "description": description, "categoryId": "22"},
        "status": status,
    }


class YouTube(Platform):
    name = "youtube"
    label = "YouTube"

    def authorize_url(self, state: str, verifier: str | None = None) -> str:
        params = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": self.settings.redirect_uri(self.name),
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def _raise(self, resp: httpx.Response) -> None:
        msg = api_error_message(resp, self.label)
        if resp.status_code == 401:
            self.mark_expired()
            raise PlatformError(msg + " — reconectá YouTube y tocá Reintentar.", token_expired=True)
        if "quotaExceeded" in resp.text or "uploadLimitExceeded" in resp.text:
            msg += " — se alcanzó el límite diario de YouTube; probá de nuevo mañana."
        raise PlatformError(msg)

    async def exchange_code(self, code: str, verifier: str | None = None) -> dict:
        resp = await self.http.post(TOKEN_URL, data={
            "code": code,
            "client_id": self.settings.google_client_id,
            "client_secret": self.settings.google_client_secret,
            "redirect_uri": self.settings.redirect_uri(self.name),
            "grant_type": "authorization_code",
        })
        if resp.status_code >= 400:
            self._raise(resp)
        tok = resp.json()
        fields = {
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token"),
            "expires_at": self.expires_in(tok.get("expires_in")),
            "status": "conectada",
        }
        resp = await self.http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                                   headers={"Authorization": f"Bearer {tok['access_token']}"})
        if resp.status_code < 400:
            items = resp.json().get("items") or []
            if items:
                fields["account_id"] = items[0]["id"]
                fields["account_name"] = items[0]["snippet"]["title"]
        self.db.save_account(self.name, **fields)
        return fields

    async def refresh(self, account: dict) -> dict:
        if not account.get("refresh_token"):
            raise PlatformError("no hay refresh token guardado")
        resp = await self.http.post(TOKEN_URL, data={
            "client_id": self.settings.google_client_id,
            "client_secret": self.settings.google_client_secret,
            "refresh_token": account["refresh_token"],
            "grant_type": "refresh_token",
        })
        if resp.status_code >= 400:
            raise PlatformError(api_error_message(resp, self.label))
        tok = resp.json()
        fields = {"access_token": tok["access_token"], "expires_at": self.expires_in(tok.get("expires_in"))}
        if tok.get("refresh_token"):
            fields["refresh_token"] = tok["refresh_token"]
        return fields

    async def publish(self, job: dict, post: dict, on_status: StatusCallback) -> PublishResult:
        token = await self.ensure_token()
        path = Path(post["path"])
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "video/mp4"
        settings = self.db.get_settings()
        meta = build_metadata(job, post, bool(settings.get("youtube_shorts_tag", True)))
        auth = {"Authorization": f"Bearer {token}"}

        resp = await self.http.post(
            UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"}, json=meta,
            headers={**auth, "X-Upload-Content-Type": ctype, "X-Upload-Content-Length": str(size)})
        if resp.status_code >= 400:
            self._raise(resp)
        session_url = resp.headers.get("Location")
        if not session_url:
            raise PlatformError("YouTube no devolvió la dirección de subida.")

        video: dict | None = None
        offset = 0
        with open(path, "rb") as fh:
            while offset < size:
                fh.seek(offset)
                chunk = fh.read(CHUNK_SIZE)
                end = offset + len(chunk) - 1
                resp = await self.http.put(session_url, content=chunk, headers={
                    **auth, "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{size}", "Content-Type": ctype,
                })
                if resp.status_code == 308:
                    rng = resp.headers.get("Range")  # p. ej. "bytes=0-8388607"
                    offset = int(rng.split("-")[1]) + 1 if rng else end + 1
                    continue
                if resp.status_code in (200, 201):
                    video = resp.json()
                    break
                self._raise(resp)
        if video is None:
            raise PlatformError("La subida a YouTube terminó sin devolver el video.")
        await on_status(states.PROCESANDO)
        video_id = video["id"]
        note = None
        publish_at = meta["status"].get("publishAt")
        if publish_at:
            note = f"Programado en YouTube: se publica solo el {publish_at} (UTC)."
        elif meta["status"]["privacyStatus"] != "public":
            note = f"Subido como {meta['status']['privacyStatus']}."
        thumb = job.get("thumbnail")
        if thumb and Path(thumb).exists():
            thumb_note = await self.set_thumbnail(video_id, Path(thumb))
            note = f"{note} {thumb_note}".strip() if note else thumb_note
        return PublishResult(status=states.PUBLICADO, url=f"https://www.youtube.com/shorts/{video_id}",
                             external_id=video_id, note=note)

    # --- miniatura ---
    async def wait_processed(self, video_id: str) -> str:
        """Espera a que YouTube termine de procesar el video. Devuelve el último estado visto."""
        waited = 0
        status = "desconocido"
        while waited <= PROCESSING_MAX_WAIT:
            token = await self.ensure_token()
            resp = await self.http.get(f"{API}/videos", params={"part": "processingDetails", "id": video_id},
                                       headers={"Authorization": f"Bearer {token}"})
            if resp.status_code < 400:
                items = resp.json().get("items") or []
                details = (items[0].get("processingDetails") or {}) if items else {}
                status = details.get("processingStatus") or status
                if status in ("succeeded", "failed", "terminated"):
                    return status
            await self.sleep(PROCESSING_POLL_SECONDS)
            waited += PROCESSING_POLL_SECONDS
        return status

    async def set_thumbnail(self, video_id: str, image: Path) -> str:
        """Pone la miniatura. Nunca hace fallar la publicación: devuelve una nota para mostrar."""
        try:
            status = await self.wait_processed(video_id)
            if status in ("failed", "terminated"):
                return "No se puso la miniatura: YouTube no pudo procesar el video."
            token = await self.ensure_token()
            resp = await self.http.post(THUMBNAIL_URL, params={"videoId": video_id}, content=image.read_bytes(),
                                        headers={"Authorization": f"Bearer {token}",
                                                 "Content-Type": content_type(image)})
        except PlatformError as exc:
            return f"No se pudo poner la miniatura: {exc.message}"
        except httpx.HTTPError as exc:
            return f"No se pudo poner la miniatura (problema de conexión: {exc.__class__.__name__})."
        if resp.status_code < 400:
            return "Miniatura puesta ✓"
        msg = api_error_message(resp, self.label)
        log.warning("thumbnails.set falló: %s", msg)
        if resp.status_code == 403:
            return ("No se pudo poner la miniatura: YouTube no dejó (HTTP 403). Casi siempre es porque el canal "
                    "no está verificado: entrá a https://www.youtube.com/verify, verificalo con tu teléfono "
                    "y cambiá la miniatura desde YouTube Studio. " + msg)
        if "uploadRateLimitExceeded" in resp.text:
            return "No se pudo poner la miniatura: subiste muchas miniaturas seguidas; probá más tarde desde YouTube Studio."
        return f"No se pudo poner la miniatura: {msg}"

    async def fetch_metrics(self, job: dict) -> Metrics:
        video_id = job.get("metrics_id") or job.get("external_id")
        if not video_id:
            raise PlatformError("No tengo el id del video de YouTube.")
        token = await self.ensure_token()
        resp = await self.http.get(f"{API}/videos", params={"part": "statistics", "id": video_id},
                                   headers={"Authorization": f"Bearer {token}"})
        if resp.status_code == 403 and "insufficient" in resp.text.lower():
            raise PlatformError("YouTube: falta el permiso de lectura (youtube.readonly). "
                                "Desconectá y volvé a conectar YouTube.")
        if resp.status_code >= 400:
            self._raise(resp)
        items = resp.json().get("items") or []
        if not items:
            raise PlatformError("YouTube no encontró el video (¿lo borraste o es de otro canal?).")
        stats = items[0].get("statistics") or {}
        note = None
        if "likeCount" not in stats:
            note = "El video tiene los likes ocultos."
        return Metrics(views=to_int(stats.get("viewCount")), likes=to_int(stats.get("likeCount")),
                       comments=to_int(stats.get("commentCount")), note=note)
