"""TikTok con la Content Posting API, en el sandbox (app registrada como Desktop, con PKCE).

Tres modos (se eligen en Ajustes):
1. **borrador** (por defecto): sube el video a la bandeja de TikTok (`inbox/video/init` + FILE_UPLOAD en
   partes). Lo terminás de publicar desde la app del celular.
2. **manual**: no llama a TikTok. Copia el video y el texto a una carpeta (`data/para-tiktok/`) y el
   trabajo queda en `listo_para_subir`. Desde la interfaz copiás el texto y abrís tiktok.com/upload.
3. **directo** (avanzado): publica directo. Sin auditoría, TikTok solo permite privacidad SELF_ONLY
   (solo vos lo ves).

PKCE (qué es): en vez de confiar solo en el "secreto" de la app, la app inventa un texto aleatorio
(verificador), manda su huella SHA-256 al pedir permiso y el verificador original al canjear el código.
En apps Desktop, TikTok pide la huella en hexadecimal.

Métricas: `POST /v2/video/query/` con el permiso `video.list` (se pide al conectar solo si está activado
en Ajustes, porque antes hay que habilitarlo en el portal de TikTok). Un borrador no tiene id de video
hasta que lo publicás desde el celular: la app lo busca sola en `POST /v2/video/list/` comparando la
descripción con el texto que mandaste (ver `app/tiktok_match.py`). Si no lo encuentra, pegás el link a mano.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx

from app import db as states
from app.platforms.base import (
    Metrics,
    Platform,
    PlatformError,
    PublishResult,
    StatusCallback,
    api_error_message,
    to_int,
)

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
API = "https://open.tiktokapis.com/v2"
TOKEN_URL = f"{API}/oauth/token/"
MB = 1024 * 1024
MIN_CHUNK = 5 * MB
CHUNK_SIZE = 10 * MB
MODES = ("borrador", "manual", "directo")
LIST_FIELDS = "id,create_time,video_description,title,duration,share_url"
LIST_MAX_PAGES = 5  # hasta 100 videos hacia atrás


VIDEO_ID_RE = re.compile(r"/(?:video|photo)/(\d{8,25})")
SHORT_HOSTS = ("vm.tiktok.com", "vt.tiktok.com", "www.tiktok.com/t/", "tiktok.com/t/")


def video_id_from_link(link: str) -> str | None:
    """Saca el id del video de un link de TikTok (o acepta el número solo)."""
    link = link.strip()
    if re.fullmatch(r"\d{8,25}", link):
        return link
    m = VIDEO_ID_RE.search(link)
    return m.group(1) if m else None


def pkce_challenge(verifier: str) -> str:
    return hashlib.sha256(verifier.encode("ascii")).hexdigest()


def chunk_plan(size: int, chunk_size: int = CHUNK_SIZE) -> tuple[int, int]:
    """Devuelve (chunk_size, total_chunk_count) según las reglas de TikTok.

    - Menos de 5 MB: va entero, en una sola parte.
    - Si no, partes de `chunk_size` (entre 5 y 64 MB); la última se queda con el resto
      (puede llegar hasta 128 MB), por eso se redondea hacia abajo.
    - Entre 10 y 20 MB: dos mitades. Con partes de 10 MB quedaría una sola, más grande que el
      `chunk_size` declarado, y TikTok lo rechaza ("The chunk size is invalid").
    """
    if size < MIN_CHUNK:
        return size, 1
    if chunk_size < size < 2 * chunk_size and size // 2 >= MIN_CHUNK:
        chunk_size = size // 2
    chunk_size = min(chunk_size, size)
    return chunk_size, max(1, size // chunk_size)


def chunk_ranges(size: int, chunk_size: int, count: int) -> list[tuple[int, int]]:
    ranges = []
    for i in range(count):
        start = i * chunk_size
        end = size - 1 if i == count - 1 else start + chunk_size - 1
        ranges.append((start, end))
    return ranges


class TikTok(Platform):
    name = "tiktok"
    label = "TikTok"
    uses_pkce = True
    poll_interval = 10.0
    max_wait = 15 * 60.0

    def mode(self) -> str:
        mode = self.db.get_settings().get("tiktok_mode", "borrador")
        return mode if mode in MODES else "borrador"

    # --- OAuth ---
    def scopes(self) -> list[str]:
        scopes = ["user.info.basic", "video.upload"]
        if self.mode() == "directo":
            scopes.append("video.publish")
        if self.db.get_settings().get("tiktok_metrics"):
            scopes.append("video.list")
        return scopes

    def authorize_url(self, state: str, verifier: str | None = None) -> str:
        assert verifier, "TikTok necesita PKCE"
        params = {
            "client_key": self.settings.tiktok_client_key,
            "scope": ",".join(self.scopes()),
            "response_type": "code",
            "redirect_uri": self.settings.redirect_uri(self.name),
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    async def _token_request(self, data: dict) -> dict:
        resp = await self.http.post(TOKEN_URL, data={
            "client_key": self.settings.tiktok_client_key,
            "client_secret": self.settings.tiktok_client_secret,
            **data,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"})
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400 or "access_token" not in body:
            raise PlatformError(api_error_message(resp, self.label))
        return body

    def _token_fields(self, tok: dict) -> dict:
        return {
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token"),
            "expires_at": self.expires_in(tok.get("expires_in")),
            "refresh_expires_at": self.expires_in(tok.get("refresh_expires_in")),
            "extra": {"scope": tok.get("scope", "")},
        }

    async def exchange_code(self, code: str, verifier: str | None = None) -> dict:
        tok = await self._token_request({
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": self.settings.redirect_uri(self.name),
            "code_verifier": verifier or "",
        })
        fields = self._token_fields(tok)
        fields["account_id"] = tok.get("open_id")
        fields["status"] = "conectada"
        resp = await self.http.get(f"{API}/user/info/", params={"fields": "open_id,display_name"},
                                   headers={"Authorization": f"Bearer {tok['access_token']}"})
        if resp.status_code < 400:
            user = (resp.json().get("data") or {}).get("user") or {}
            fields["account_name"] = user.get("display_name")
        self.db.save_account(self.name, **fields)
        return fields

    async def refresh(self, account: dict) -> dict:
        if not account.get("refresh_token"):
            raise PlatformError("no hay refresh token guardado")
        tok = await self._token_request({"grant_type": "refresh_token",
                                         "refresh_token": account["refresh_token"]})
        return self._token_fields(tok)

    # --- llamadas a la API ---
    async def _api(self, path: str, token: str, payload: dict) -> dict:
        resp = await self.http.post(f"{API}{path}", json=payload, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
        try:
            body = resp.json()
        except ValueError:
            body = {}
        err = body.get("error") or {}
        code = err.get("code", "ok" if resp.status_code < 400 else "error")
        if resp.status_code >= 400 or code != "ok":
            msg = f"TikTok: {err.get('message') or code} ({code}, HTTP {resp.status_code})"
            expired = code in ("access_token_invalid", "scope_not_authorized", "token_not_authorized_for_specified_url") \
                or resp.status_code == 401
            if code == "access_token_invalid" or resp.status_code == 401:
                self.mark_expired()
                msg += " — reconectá TikTok y tocá Reintentar."
            elif code == "scope_not_authorized":
                msg += " — falta un permiso: reconectá TikTok (y revisá los scopes de la app)."
            elif code == "spam_risk_too_many_pending_share":
                msg += " — tenés demasiados borradores pendientes en TikTok (máx. 5 por día)."
            raise PlatformError(msg, token_expired=expired)
        return body.get("data") or {}

    async def _upload_chunks(self, upload_url: str, path: Path, chunk_size: int, count: int) -> None:
        size = path.stat().st_size
        ctype = "video/quicktime" if path.suffix.lower() == ".mov" else (
            "video/webm" if path.suffix.lower() == ".webm" else "video/mp4")
        with open(path, "rb") as fh:
            for start, end in chunk_ranges(size, chunk_size, count):
                fh.seek(start)
                data = fh.read(end - start + 1)
                resp = await self.http.put(upload_url, content=data, headers={
                    "Content-Type": ctype, "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {start}-{end}/{size}"})
                if resp.status_code not in (200, 201, 206):
                    raise PlatformError(api_error_message(resp, self.label) + " (al subir el video)")

    async def _wait_status(self, token: str, publish_id: str, done: set[str]) -> dict:
        deadline = time.monotonic() + self.max_wait
        while True:
            data = await self._api("/post/publish/status/fetch/", token, {"publish_id": publish_id})
            status = data.get("status")
            if status in done:
                return data
            if status == "FAILED":
                raise PlatformError(f"TikTok rechazó el video: {data.get('fail_reason') or 'sin motivo'}")
            if time.monotonic() >= deadline:
                raise PlatformError(f"TikTok sigue procesando el video ({status}). Revisá la app de TikTok.")
            await self.sleep(self.poll_interval)

    # --- publicación ---
    async def publish(self, job: dict, post: dict, on_status: StatusCallback) -> PublishResult:
        mode = self.mode()
        if mode == "manual":
            return self.prepare_manual(job, post)
        token = await self.ensure_token()
        path = Path(post["path"])
        size = path.stat().st_size
        chunk_size, count = chunk_plan(size)
        source_info = {"source": "FILE_UPLOAD", "video_size": size,
                       "chunk_size": chunk_size, "total_chunk_count": count}

        if mode == "directo":
            creator = await self._api("/post/publish/creator_info/query/", token, {})
            options = creator.get("privacy_level_options") or []
            if options and "SELF_ONLY" not in options:
                raise PlatformError("TikTok no ofrece la privacidad SELF_ONLY para esta cuenta.")
            max_sec = creator.get("max_video_post_duration_sec")
            duration = (post.get("validation") or {}).get("info", {}).get("duration") or 0
            if max_sec and duration > max_sec:
                raise PlatformError(f"El video dura más que el máximo de tu cuenta ({max_sec} s).")
            data = await self._api("/post/publish/video/init/", token, {
                "post_info": {
                    "title": job.get("text") or "",
                    "privacy_level": "SELF_ONLY",  # sin auditoría es la única permitida
                    "disable_duet": False, "disable_comment": False, "disable_stitch": False,
                },
                "source_info": source_info,
            })
            done = {"PUBLISH_COMPLETE"}
        else:
            data = await self._api("/post/publish/inbox/video/init/", token, {"source_info": source_info})
            done = {"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"}

        publish_id = data["publish_id"]
        await self._upload_chunks(data["upload_url"], path, chunk_size, count)
        await on_status(states.PROCESANDO)
        result = await self._wait_status(token, publish_id, done)

        if mode == "directo":
            ids = result.get("publicaly_available_post_id") or []
            account = self.db.get_account(self.name) or {}
            url = None
            if ids and account.get("account_name"):
                url = f"https://www.tiktok.com/@{account['account_name']}/video/{ids[0]}"
            return PublishResult(states.PUBLICADO, url=url, external_id=publish_id,
                                 metrics_id=str(ids[0]) if ids else None,
                                 note="Publicado como privado (SELF_ONLY): solo vos lo ves.")
        return PublishResult(states.BORRADOR_ENVIADO, external_id=publish_id,
                             note="Abrí TikTok en el celular: el video está en tus notificaciones/bandeja "
                                  "para terminar de publicarlo.")

    def prepare_manual(self, job: dict, post: dict) -> PublishResult:
        src = Path(post["path"])
        folder = self.settings.manual_dir / f"publicacion-{post['id']}"
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / post["filename"]
        if not dest.exists():
            shutil.copy2(src, dest)
        (folder / "texto.txt").write_text(job.get("text") or "", encoding="utf-8")
        return PublishResult(states.LISTO_PARA_SUBIR, url="https://www.tiktok.com/upload",
                             note=f"Video y texto listos en {folder}")

    # --- métricas ---
    async def resolve_link(self, link: str) -> str:
        """Devuelve el id del video. Los links cortos (vm.tiktok.com/...) se siguen hasta el link largo."""
        vid = video_id_from_link(link)
        if vid:
            return vid
        if any(h in link for h in SHORT_HOSTS):
            try:
                resp = await self.http.get(link if link.startswith("http") else "https://" + link,
                                           follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
                vid = video_id_from_link(str(resp.url))
            except httpx.HTTPError:
                vid = None
            if vid:
                return vid
        raise PlatformError("No reconozco ese link de TikTok. Copiá el link del video "
                            "(Compartir → Copiar link) y pegalo acá.")

    def video_list_problem(self) -> str | None:
        """Por qué no se puede usar /v2/video/ (métricas y búsqueda de videos), o None si se puede."""
        if not self.db.get_settings().get("tiktok_metrics"):
            return "Activá «Métricas de TikTok» en Ajustes."
        if not (self.db.get_account(self.name) or {}).get("access_token"):
            return "Conectá TikTok."
        return self.scope_problem()

    def scope_problem(self) -> str | None:
        granted = ((self.db.get_account(self.name) or {}).get("extra") or {}).get("scope", "")
        if granted and "video.list" not in granted:
            return ("TikTok: falta el permiso video.list. Activá «Métricas de TikTok» en Ajustes, "
                    "agregá el scope video.list en el portal de TikTok y reconectá TikTok.")
        return None

    async def _video_api(self, path: str, fields: str, payload: dict) -> dict:
        """POST a /v2/video/... con el manejo de errores de TikTok. Devuelve `data`."""
        token = await self.ensure_token()
        problem = self.scope_problem()
        if problem:
            raise PlatformError(problem)
        resp = await self.http.post(
            f"{API}{path}", params={"fields": fields}, json=payload,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
        try:
            body = resp.json()
        except ValueError:
            body = {}
        err = body.get("error") or {}
        code = err.get("code", "ok" if resp.status_code < 400 else "error")
        if resp.status_code >= 400 or code != "ok":
            msg = f"TikTok: {err.get('message') or code} ({code}, HTTP {resp.status_code})"
            if code == "access_token_invalid" or resp.status_code == 401:
                self.mark_expired()
                raise PlatformError(msg + " — reconectá TikTok.", token_expired=True)
            if code == "scope_not_authorized":
                msg += (" — falta el permiso video.list: activá «Métricas de TikTok» en Ajustes, "
                        "agregalo en el portal de TikTok y reconectá.")
            raise PlatformError(msg)
        return body.get("data") or {}

    async def fetch_metrics(self, job: dict) -> Metrics:
        video_id = job.get("metrics_id")
        if not video_id:
            raise PlatformError("Falta vincular el video: pegá el link del TikTok publicado.")
        data = await self._video_api("/video/query/", "id,view_count,like_count,comment_count,share_count",
                                     {"filters": {"video_ids": [video_id]}})
        videos = data.get("videos") or []
        if not videos:
            raise PlatformError("TikTok no devolvió ese video: revisá que sea de la cuenta conectada.")
        v = videos[0]
        return Metrics(views=to_int(v.get("view_count")), likes=to_int(v.get("like_count")),
                       comments=to_int(v.get("comment_count")), shares=to_int(v.get("share_count")))

    async def list_videos(self, since: datetime, max_pages: int = LIST_MAX_PAGES) -> list[dict]:
        """Tus videos públicos desde `since` (TikTok los da del más nuevo al más viejo, de a 20)."""
        videos: list[dict] = []
        cursor = None
        for _ in range(max_pages):
            payload: dict = {"max_count": 20}
            if cursor:
                payload["cursor"] = cursor
            data = await self._video_api("/video/list/", LIST_FIELDS, payload)
            page = data.get("videos") or []
            videos.extend(page)
            oldest = min((to_int(v.get("create_time")) or 0 for v in page), default=0)
            if not page or not data.get("has_more") or oldest < since.timestamp():
                break
            cursor = data.get("cursor")
            if not cursor:
                break
        return videos
