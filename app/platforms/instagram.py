"""Instagram (Reels) con Unified login / Facebook Login for Business (graph.facebook.com).

Conectar la cuenta (paso a paso):
1. El botón "Conectar" te manda al diálogo de login de Facebook con el `config_id` de tu configuración
   de Facebook Login for Business (ahí se definen los permisos `instagram_basic` +
   `instagram_content_publish` y el tipo de token).
2. Facebook vuelve a la app con un código, que se canjea por un token en `oauth/access_token`.
   Con un token de *system user* con vencimiento "Never", no hace falta renovarlo nunca.
3. La app busca el ID de tu cuenta de Instagram (o usa INSTAGRAM_USER_ID del .env).

Publicar (paso a paso):
1. Crear un "contenedor" de Reel en `/<IG_ID>/media`.
   - Por defecto con `upload_type=resumable` y después se manda el archivo directo a
     `rupload.facebook.com` (subida directa, sin túnel).
   - Plan B (`INSTAGRAM_UPLOAD=tunnel`): se abre el túnel temporal y se pasa la URL en `video_url`.
   - Los clips de más de 40 s van directo al túnel: Instagram rechaza la subida directa de clips largos
     ("Request processing failed"), así que no perdemos tiempo probándola.
2. Consultar `status_code` hasta FINISHED (o ERROR).
3. `media_publish` con `creation_id`: el Reel sale publicado. Después se pide el `permalink`.

Métricas (paso a paso):
1. `/<MEDIA_ID>?fields=like_count,comments_count`: alcanza con `instagram_basic`.
2. `/<MEDIA_ID>/insights?metric=views,shares`: necesita además `instagram_manage_insights`
   (y `pages_read_engagement`) en la configuración de Facebook Login for Business.
   Si falta, se muestran likes y comentarios y un aviso para agregar el permiso.
"""
from __future__ import annotations

import logging
import shutil
import time
from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from pathlib import Path
from typing import AsyncIterator, Callable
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
from app.tunnel import open_tunnel

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
# Probado en dic. 2026: hasta ~35 s la subida directa anda; desde ~45 s Instagram la rechaza.
DIRECT_MAX_SECONDS = 40
# La subida directa a veces falla y al rato anda con el mismo archivo: se prueba unas veces antes del túnel.
DIRECT_ATTEMPTS = 3
DIALOG = "https://www.facebook.com"
READ_CHUNK = 1024 * 1024

def _duration(post: dict) -> float:
    """Duración del clip en segundos, sacada de la validación que se hizo al subirlo (0 si no se sabe)."""
    info = (post.get("validation") or {}).get("info") or {}
    try:
        return float(info.get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0


class ResumableUploadError(PlatformError):
    """La subida directa a rupload falló (se puede intentar el plan B del túnel)."""


TunnelFactory = Callable[[Path], AbstractAsyncContextManager[str]]


async def _file_chunks(path: Path) -> AsyncIterator[bytes]:
    with open(path, "rb") as fh:
        while chunk := fh.read(READ_CHUNK):
            yield chunk


class Instagram(Platform):
    name = "instagram"
    label = "Instagram"
    refresh_margin = timedelta(days=10)
    poll_interval = 20.0
    max_wait = 5 * 60.0
    max_wait_tunnel = 20 * 60.0  # por túnel Instagram tiene que bajar el video: puede tardar bastante más

    def __init__(self, *args, tunnel_factory: TunnelFactory | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tunnel_factory = tunnel_factory or (
            lambda path, progress=None: open_tunnel(path, self.settings.cloudflared_path,
                                                    ffmpeg=self.settings.ffmpeg_path, progress=progress))

    @property
    def version(self) -> str:
        return self.settings.instagram_graph_version

    @property
    def graph(self) -> str:
        return f"{GRAPH}/{self.version}"

    # --- OAuth ---
    def authorize_url(self, state: str, verifier: str | None = None) -> str:
        params = {
            "client_id": self.settings.instagram_app_id,
            "config_id": self.settings.instagram_config_id,
            "redirect_uri": self.settings.redirect_uri(self.name),
            "response_type": "code",
            "override_default_response_type": "true",
            "state": state,
        }
        return f"{DIALOG}/{self.version}/dialog/oauth?{urlencode(params)}"

    def _check(self, resp: httpx.Response) -> dict:
        if resp.status_code >= 400:
            msg = api_error_message(resp, self.label)
            expired = False
            try:
                err = resp.json().get("error") or {}
                expired = isinstance(err, dict) and err.get("code") == 190
            except ValueError:
                pass
            if expired:
                self.mark_expired()
                msg += " — el token venció o fue revocado: reconectá Instagram y tocá Reintentar."
            raise PlatformError(msg, token_expired=expired)
        return resp.json()

    async def _find_ig_account(self, token: str) -> tuple[str, str | None]:
        """Devuelve (IG user id, username). Prueba varias formas porque depende de cómo esté armada la cuenta."""
        if self.settings.instagram_user_id:
            uid = self.settings.instagram_user_id
            resp = await self.http.get(f"{self.graph}/{uid}", params={"fields": "username", "access_token": token})
            return uid, (resp.json().get("username") if resp.status_code < 400 else None)
        # 1) cuentas de IG asignadas directamente (system user / portfolio de negocio)
        resp = await self.http.get(f"{self.graph}/me/assigned_instagram_accounts",
                                   params={"fields": "id,username", "access_token": token})
        if resp.status_code < 400:
            items = resp.json().get("data") or []
            if items:
                return str(items[0]["id"]), items[0].get("username")
        # 2) cuenta de IG vinculada a una página de Facebook
        resp = await self.http.get(f"{self.graph}/me/accounts", params={
            "fields": "name,instagram_business_account{id,username}", "access_token": token})
        if resp.status_code < 400:
            for page in resp.json().get("data") or []:
                ig = page.get("instagram_business_account")
                if ig and ig.get("id"):
                    return str(ig["id"]), ig.get("username")
        raise PlatformError(
            "Me conecté a Meta, pero no encontré tu cuenta de Instagram. Revisá que la configuración de "
            "Facebook Login for Business tenga tu cuenta de IG como asset, o poné su ID en INSTAGRAM_USER_ID "
            "del .env y volvé a conectar.")

    async def exchange_code(self, code: str, verifier: str | None = None) -> dict:
        resp = await self.http.get(f"{self.graph}/oauth/access_token", params={
            "client_id": self.settings.instagram_app_id,
            "client_secret": self.settings.instagram_app_secret,
            "redirect_uri": self.settings.redirect_uri(self.name),
            "code": code,
        })
        tok = self._check(resp)
        token, expires_in = tok["access_token"], tok.get("expires_in")
        if expires_in and int(expires_in) < 7 * 86400:
            # token de usuario corto -> largo (60 días). Un token de system user "Never" no trae expires_in.
            long = await self._exchange_long_lived(token)
            token, expires_in = long["access_token"], long.get("expires_in")
        ig_id, username = await self._find_ig_account(token)
        fields = {
            "access_token": token,
            "refresh_token": None,
            "expires_at": self.expires_in(expires_in),
            "account_id": ig_id,
            "account_name": username,
            "status": "conectada",
        }
        self.db.save_account(self.name, **fields)
        return fields

    async def _exchange_long_lived(self, token: str) -> dict:
        resp = await self.http.get(f"{self.graph}/oauth/access_token", params={
            "grant_type": "fb_exchange_token",
            "client_id": self.settings.instagram_app_id,
            "client_secret": self.settings.instagram_app_secret,
            "fb_exchange_token": token,
        })
        if resp.status_code >= 400:
            raise PlatformError(api_error_message(resp, self.label))
        return resp.json()

    async def refresh(self, account: dict) -> dict:
        body = await self._exchange_long_lived(account["access_token"])
        return {"access_token": body["access_token"], "expires_at": self.expires_in(body.get("expires_in"))}

    # --- publicación ---
    async def _wait_finished(self, container_id: str, token: str, max_wait: float | None = None,
                             on_status: StatusCallback | None = None) -> None:
        max_wait = max_wait or self.max_wait
        started = time.monotonic()
        deadline = started + max_wait
        while True:
            resp = await self.http.get(f"{self.graph}/{container_id}", params={
                "fields": "status_code,status", "access_token": token})
            info = self._check(resp)
            code = info.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise PlatformError(f"Instagram no pudo procesar el video: {info.get('status') or code}")
            if time.monotonic() >= deadline:
                raise PlatformError(f"Instagram tardó más de {int(max_wait // 60)} minutos en procesar el video.",
                                    retriable=True)
            if on_status:
                minutes = int((time.monotonic() - started) // 60)
                await on_status(states.PROCESANDO, "Instagram está bajando y procesando el video"
                                + (f" (lleva {minutes} min)…" if minutes else "…"))
            await self.sleep(self.poll_interval)

    async def _upload_resumable(self, ig_id: str, token: str, caption: str, path: Path,
                                on_status: StatusCallback) -> str:
        resp = await self.http.post(f"{self.graph}/{ig_id}/media", data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption,
            "share_to_feed": "true", "access_token": token,
        })
        created = self._check(resp)
        container_id = created["id"]
        # Meta recomienda usar la dirección `uri` que devuelve, en vez de armarla a mano
        upload_url = created.get("uri") or f"{RUPLOAD}/{self.version}/{container_id}"
        size = path.stat().st_size
        resp = await self.http.post(
            upload_url, content=_file_chunks(path),
            headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
                     "Content-Length": str(size)},
            timeout=httpx.Timeout(600, connect=30))
        body = {}
        try:
            body = resp.json()
        except ValueError:
            pass
        if resp.status_code >= 400 or not body.get("success"):
            detail = body.get("debug_info", {}).get("message") if isinstance(body.get("debug_info"), dict) else None
            raise ResumableUploadError(
                f"Instagram: falló la subida directa del video ({detail or api_error_message(resp, self.label)}).")
        await on_status(states.PROCESANDO)
        await on_status(states.PROCESANDO, "Instagram está procesando el video…")
        await self._wait_finished(container_id, token)
        return container_id

    async def _upload_resumable_with_retries(self, ig_id: str, token: str, caption: str, path: Path,
                                             on_status: StatusCallback) -> str:
        for attempt in range(1, DIRECT_ATTEMPTS + 1):
            try:
                await on_status(states.SUBIENDO,
                                f"Subiendo el video directo a Instagram (intento {attempt} de {DIRECT_ATTEMPTS})…")
                return await self._upload_resumable(ig_id, token, caption, path, on_status)
            except ResumableUploadError as exc:
                if attempt == DIRECT_ATTEMPTS:
                    raise
                log.warning("Instagram: subida directa, intento %s de %s falló (%s); pruebo de nuevo",
                            attempt, DIRECT_ATTEMPTS, exc.message)
                await self.sleep(5)
        raise AssertionError("inalcanzable")  # pragma: no cover

    async def _upload_tunnel(self, ig_id: str, token: str, caption: str, path: Path,
                             on_status: StatusCallback) -> str:
        async def progress(msg: str) -> None:
            await on_status(states.SUBIENDO, msg)

        async with self.tunnel_factory(path, progress=progress) as video_url:
            await on_status(states.SUBIENDO, "Túnel listo: le paso el video a Instagram…")
            resp = await self.http.post(f"{self.graph}/{ig_id}/media", data={
                "media_type": "REELS", "video_url": video_url, "caption": caption,
                "share_to_feed": "true", "access_token": token,
            })
            container_id = self._check(resp)["id"]
            await on_status(states.PROCESANDO, "Instagram está bajando y procesando el video…")
            await self._wait_finished(container_id, token, self.max_wait_tunnel, on_status)
        return container_id  # acá el túnel ya está cerrado

    async def publish(self, job: dict, post: dict, on_status: StatusCallback) -> PublishResult:
        token = await self.ensure_token()
        account = self.db.get_account(self.name) or {}
        ig_id = account.get("account_id")
        if not ig_id:
            raise PlatformError("Falta el ID de la cuenta de Instagram: reconectá Instagram.", token_expired=True)
        path = Path(post["path"])
        caption = job.get("text") or ""
        note = None
        duration = _duration(post)
        if self.settings.instagram_upload == "tunnel":
            container_id = await self._upload_tunnel(ig_id, token, caption, path, on_status)
        elif duration > DIRECT_MAX_SECONDS and self.tunnel_available():
            log.info("Instagram: clip de %.0f s, va directo al túnel", duration)
            container_id = await self._upload_tunnel(ig_id, token, caption, path, on_status)
            note = (f"Clip de más de {DIRECT_MAX_SECONDS} s: se subió por el túnel "
                    "(Instagram rechaza la subida directa de clips largos).")
        else:
            try:
                container_id = await self._upload_resumable_with_retries(ig_id, token, caption, path, on_status)
            except ResumableUploadError as exc:
                if not self.tunnel_available():
                    raise PlatformError(
                        exc.message + " Plan B: instalá cloudflared (en PowerShell: "
                        "winget install --id Cloudflare.cloudflared), reiniciá la app y tocá Reintentar: "
                        "la app usa el túnel sola cuando la subida directa falla.") from exc
                log.warning("Instagram: subida directa falló (%s); pruebo con el túnel", exc.message)
                await on_status(states.SUBIENDO)
                try:
                    container_id = await self._upload_tunnel(ig_id, token, caption, path, on_status)
                except PlatformError as tunnel_exc:
                    tunnel_exc.message += f" Antes había fallado la subida directa: {exc.message}"
                    raise
                note = f"La subida directa falló ({exc.message}); se publicó usando el túnel (plan B)."

        resp = await self.http.post(f"{self.graph}/{ig_id}/media_publish", data={
            "creation_id": container_id, "access_token": token})
        media_id = self._check(resp)["id"]
        url = None
        try:
            resp = await self.http.get(f"{self.graph}/{media_id}", params={
                "fields": "permalink", "access_token": token})
            if resp.status_code < 400:
                url = resp.json().get("permalink")
        except httpx.HTTPError:
            pass
        return PublishResult(status=states.PUBLICADO, url=url, external_id=str(media_id), note=note)

    def tunnel_available(self) -> bool:
        return shutil.which(self.settings.cloudflared_path) is not None

    async def fetch_metrics(self, job: dict) -> Metrics:
        media_id = job.get("metrics_id") or job.get("external_id")
        if not media_id:
            raise PlatformError("No tengo el id del Reel de Instagram.")
        token = await self.ensure_token()
        resp = await self.http.get(f"{self.graph}/{media_id}", params={
            "fields": "like_count,comments_count", "access_token": token})
        basic = self._check(resp)
        metrics = Metrics(likes=to_int(basic.get("like_count")), comments=to_int(basic.get("comments_count")))
        resp = await self.http.get(f"{self.graph}/{media_id}/insights", params={
            "metric": "views,shares", "access_token": token})
        if resp.status_code >= 400:
            msg = api_error_message(resp, self.label)
            log.info("Instagram insights no disponibles: %s", msg)
            metrics.note = ("Las vistas y compartidos necesitan el permiso instagram_manage_insights: "
                            "agregalo en la configuración de Facebook Login for Business y reconectá "
                            f"Instagram. ({msg})")
            return metrics
        for item in resp.json().get("data") or []:
            values = item.get("values") or []
            value = to_int(values[0].get("value")) if values else None
            if item.get("name") == "views":
                metrics.views = value
            elif item.get("name") == "shares":
                metrics.shares = value
        if metrics.views is None:
            metrics.note = "Instagram todavía no informa vistas (puede tardar hasta 48 h)."
        return metrics
