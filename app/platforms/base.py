"""Interfaz común de las tres redes.

Cada red (Instagram, YouTube, TikTok) implementa lo mismo:
- `authorize_url`: la dirección a la que te manda el botón "Conectar" (OAuth).
- `exchange_code`: cambia el código que devuelve la red por tokens y guarda la cuenta.
- `refresh`: renueva el token de acceso antes de que venza.
- `publish`: publica un trabajo y devuelve el resultado.
- `fetch_metrics`: trae vistas, likes, comentarios (y compartidos si la red lo da) de lo publicado.
Así se pueden probar y reintentar por separado.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Awaitable, Callable

import httpx

from app.config import Settings
from app.db import Database, iso, now_utc, parse_iso

# on_status(estado, nota=None): la nota es un texto de progreso que se ve en pantalla mientras sube
StatusCallback = Callable[..., Awaitable[None]]


@dataclass
class PublishResult:
    status: str  # publicado | borrador_enviado | listo_para_subir
    url: str | None = None
    external_id: str | None = None
    note: str | None = None
    metrics_id: str | None = None  # id del video para métricas, si no es external_id


@dataclass
class Metrics:
    """Números de una publicación. None = la red no lo informa (o falta permiso)."""
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    note: str | None = None  # aviso, p. ej. "las vistas necesitan otro permiso"

    def as_dict(self) -> dict:
        return {"views": self.views, "likes": self.likes, "comments": self.comments,
                "shares": self.shares, "note": self.note}


def to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class PlatformError(Exception):
    def __init__(self, message: str, token_expired: bool = False, retriable: bool = False):
        super().__init__(message)
        self.message = message
        self.token_expired = token_expired
        # retriable = falla pasajera (por ejemplo, el túnel no levantó): la app reintenta sola más tarde
        self.retriable = retriable


def api_error_message(resp: httpx.Response, platform: str) -> str:
    """Saca un mensaje legible del error que devuelve la API."""
    try:
        body = resp.json()
    except ValueError:
        return f"{platform}: HTTP {resp.status_code} {resp.text[:200]}"
    err: Any = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        msg = err.get("error_user_msg") or err.get("message") or err.get("code")
        if not msg and isinstance(err.get("errors"), list) and err["errors"]:
            msg = err["errors"][0].get("message")
        return f"{platform}: {msg} (HTTP {resp.status_code})"
    if isinstance(err, str):
        desc = body.get("error_description") or body.get("error_message") or ""
        return f"{platform}: {err} {desc}".strip() + f" (HTTP {resp.status_code})"
    if isinstance(body, dict) and body.get("error_message"):
        return f"{platform}: {body['error_message']} (HTTP {resp.status_code})"
    return f"{platform}: HTTP {resp.status_code} {str(body)[:200]}"


class Platform:
    name: str = ""
    label: str = ""
    uses_pkce: bool = False
    # renovar el token cuando le quede menos que esto
    refresh_margin: timedelta = timedelta(minutes=5)

    def __init__(self, settings: Settings, db: Database, http: httpx.AsyncClient | None = None,
                 sleep: Callable[[float], Awaitable[None]] | None = None):
        self.settings = settings
        self.db = db
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20))
        self.sleep = sleep or asyncio.sleep

    # --- OAuth ---
    def authorize_url(self, state: str, verifier: str | None = None) -> str:
        raise NotImplementedError

    async def exchange_code(self, code: str, verifier: str | None = None) -> dict:
        raise NotImplementedError

    async def refresh(self, account: dict) -> dict:
        """Devuelve los campos nuevos de la cuenta (access_token, expires_at, ...)."""
        raise NotImplementedError

    def missing_credentials(self) -> list[str]:
        return self.settings.missing_credentials(self.name)

    def needs_refresh(self, account: dict) -> bool:
        exp = parse_iso(account.get("expires_at"))
        return exp is not None and exp - now_utc() < self.refresh_margin

    async def ensure_token(self) -> str:
        account = self.db.get_account(self.name)
        if not account or not account.get("access_token"):
            raise PlatformError(f"{self.label} no está conectada. Conectala en la pantalla Cuentas.",
                                token_expired=True)
        if self.needs_refresh(account):
            try:
                fields = await self.refresh(account)
            except PlatformError as exc:
                self.db.save_account(self.name, status="vencida")
                raise PlatformError(
                    f"El token de {self.label} venció y no se pudo renovar ({exc.message}). "
                    "Reconectá la cuenta y tocá Reintentar.", token_expired=True) from exc
            fields["status"] = "conectada"
            self.db.save_account(self.name, **fields)
            account = self.db.get_account(self.name)
        assert account
        return account["access_token"]

    def mark_expired(self) -> None:
        if self.db.get_account(self.name):
            self.db.save_account(self.name, status="vencida")

    @staticmethod
    def expires_in(seconds: int | float | None) -> str | None:
        if not seconds:
            return None
        return iso(now_utc() + timedelta(seconds=int(seconds)))

    # --- publicación ---
    async def publish(self, job: dict, post: dict, on_status: StatusCallback) -> PublishResult:
        raise NotImplementedError

    # --- métricas ---
    async def fetch_metrics(self, job: dict) -> Metrics:
        """`job` trae `metrics_id` o `external_id` con el id del video en la red."""
        raise NotImplementedError

    async def aclose(self) -> None:
        await self.http.aclose()
