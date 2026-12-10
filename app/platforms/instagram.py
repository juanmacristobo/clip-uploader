"""Instagram (Reels) con la "Instagram API with Instagram Login" (graph.instagram.com).

Flujo de publicación (paso a paso):
1. Abrir el túnel temporal: el video queda en una URL pública https://<aleatorio>.trycloudflare.com/m/<token>.mp4
2. Crear un "contenedor" (media_type=REELS) pasándole esa URL en `video_url`. Meta descarga el video.
3. Consultar `status_code` del contenedor hasta que diga FINISHED (o ERROR).
4. Cerrar el túnel (Meta ya tiene el archivo).
5. `media_publish`: el Reel sale publicado. Después pedimos el `permalink` para mostrar el link.
"""
from __future__ import annotations

import time
from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

import httpx

from app import db as states
from app.platforms.base import Platform, PlatformError, PublishResult, StatusCallback, api_error_message
from app.tunnel import open_tunnel

AUTH_URL = "https://www.instagram.com/oauth/authorize"
TOKEN_URL = "https://api.instagram.com/oauth/access_token"
GRAPH = "https://graph.instagram.com"
SCOPES = ["instagram_business_basic", "instagram_business_content_publish"]

TunnelFactory = Callable[[Path], AbstractAsyncContextManager[str]]


class Instagram(Platform):
    name = "instagram"
    label = "Instagram"
    refresh_margin = timedelta(days=10)  # el token largo dura 60 días; se renueva con tiempo
    poll_interval = 20.0
    max_wait = 5 * 60.0

    def __init__(self, *args, tunnel_factory: TunnelFactory | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tunnel_factory = tunnel_factory or (
            lambda path: open_tunnel(path, self.settings.cloudflared_path))

    @property
    def graph(self) -> str:
        return f"{GRAPH}/{self.settings.instagram_graph_version}"

    # --- OAuth ---
    def authorize_url(self, state: str, verifier: str | None = None) -> str:
        params = {
            "client_id": self.settings.instagram_app_id,
            "redirect_uri": self.settings.redirect_uri(self.name),
            "response_type": "code",
            "scope": ",".join(SCOPES),
            "state": state,
            "enable_fb_login": "0",
        }
        return f"{AUTH_URL}?{urlencode(params)}"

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

    async def exchange_code(self, code: str, verifier: str | None = None) -> dict:
        code = code.split("#_")[0]
        resp = await self.http.post(TOKEN_URL, data={
            "client_id": self.settings.instagram_app_id,
            "client_secret": self.settings.instagram_app_secret,
            "grant_type": "authorization_code",
            "redirect_uri": self.settings.redirect_uri(self.name),
            "code": code,
        })
        body = self._check(resp)
        if isinstance(body.get("data"), list) and body["data"]:
            body = body["data"][0]
        short_token = body["access_token"]
        # token corto (1 h) -> token largo (60 días)
        resp = await self.http.get(f"{GRAPH}/access_token", params={
            "grant_type": "ig_exchange_token",
            "client_secret": self.settings.instagram_app_secret,
            "access_token": short_token,
        })
        long = self._check(resp)
        token = long["access_token"]
        resp = await self.http.get(f"{self.graph}/me", params={
            "fields": "user_id,username", "access_token": token})
        me = self._check(resp)
        fields = {
            "access_token": token,
            "refresh_token": None,
            "expires_at": self.expires_in(long.get("expires_in")),
            "account_id": str(me.get("user_id") or body.get("user_id") or me.get("id")),
            "account_name": me.get("username"),
            "status": "conectada",
            "extra": {"token_obtained_at": time.time()},
        }
        self.db.save_account(self.name, **fields)
        return fields

    async def refresh(self, account: dict) -> dict:
        resp = await self.http.get(f"{GRAPH}/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": account["access_token"]})
        if resp.status_code >= 400:
            raise PlatformError(api_error_message(resp, self.label))
        body = resp.json()
        return {"access_token": body["access_token"], "expires_at": self.expires_in(body.get("expires_in")),
                "extra": {"token_obtained_at": time.time()}}

    def needs_refresh(self, account: dict) -> bool:
        # Instagram solo deja renovar un token que tenga al menos 24 h
        obtained = (account.get("extra") or {}).get("token_obtained_at")
        if obtained and time.time() - obtained < 24 * 3600:
            return False
        return super().needs_refresh(account)

    # --- publicación ---
    async def publish(self, job: dict, post: dict, on_status: StatusCallback) -> PublishResult:
        token = await self.ensure_token()
        account = self.db.get_account(self.name) or {}
        ig_id = account.get("account_id") or "me"
        path = Path(post["path"])
        container_id: str | None = None

        async with self.tunnel_factory(path) as video_url:
            resp = await self.http.post(f"{self.graph}/{ig_id}/media", data={
                "media_type": "REELS",
                "video_url": video_url,
                "caption": job.get("text") or "",
                "share_to_feed": "true",
                "access_token": token,
            })
            container_id = self._check(resp)["id"]
            await on_status(states.PROCESANDO)
            deadline = time.monotonic() + self.max_wait
            while True:
                resp = await self.http.get(f"{self.graph}/{container_id}", params={
                    "fields": "status_code,status", "access_token": token})
                info = self._check(resp)
                code = info.get("status_code")
                if code == "FINISHED":
                    break
                if code in ("ERROR", "EXPIRED"):
                    raise PlatformError(f"Instagram no pudo procesar el video: {info.get('status') or code}")
                if time.monotonic() >= deadline:
                    raise PlatformError("Instagram tardó más de 5 minutos en procesar el video.")
                await self.sleep(self.poll_interval)
        # acá el túnel ya está cerrado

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
        return PublishResult(status=states.PUBLICADO, url=url, external_id=str(media_id))
