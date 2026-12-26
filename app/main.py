"""App web (FastAPI): la interfaz en http://localhost:8000 y su API.

Para arrancar: `uv run app` (o `python -m app`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import uuid
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import db as st
from app.clip_text import read_clip_text
from app.config import Settings, load_settings
from app.db import Database, parse_iso
from app.envfile import CredentialError, credentials_view, save_credentials
from app.platforms.base import Platform, PlatformError
from app.platforms.instagram import Instagram
from app.platforms.tiktok import MODES as TIKTOK_MODES
from app.platforms.tiktok import TikTok
from app.platforms.youtube import YouTube
from app.scheduler import Scheduler
from app.service import PLATFORMS, Publisher
from app.thumbnail import MAX_IMAGE_BYTES, ThumbnailError, extract_frame, image_kind
from app.validate import ProbeError, validate_file
from app.watcher import FolderWatcher

log = logging.getLogger("clip-uploader")
STATIC = Path(__file__).parent / "static"
NO_CACHE = {"Cache-Control": "no-cache"}  # el navegador revisa si cambió (ETag) antes de usar su copia


class FreshStaticFiles(StaticFiles):
    """Archivos de la interfaz sin caché vieja: después de actualizar la app se ve la versión nueva."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers.update(NO_CACHE)
        return resp
ALLOWED_EXT = {".mp4", ".mov", ".m4v", ".webm"}
TEXT_LIMITS = {"instagram": 2200, "youtube": 5000, "tiktok": 2200}


class Target(BaseModel):
    text: str = ""
    title: str | None = None
    privacy: str | None = None
    # Miniatura (solo YouTube): un segundo del clip o el id de una imagen subida con /api/thumbnails
    thumbnail_time: float | None = None
    thumbnail_image: str | None = None


class NewPost(BaseModel):
    upload_id: str
    filename: str
    base_text: str = ""
    scheduled_at: str | None = None
    targets: dict[str, Target] = Field(default_factory=dict)
    inbox_id: int | None = None  # si el clip vino de la carpeta vigilada


class Reschedule(BaseModel):
    scheduled_at: str


class TemplateIn(BaseModel):
    name: str
    text: str


class LinkIn(BaseModel):
    link: str


class CredentialsIn(BaseModel):
    values: dict[str, str]


class SettingsIn(BaseModel):
    tiktok_mode: str | None = None
    tiktok_metrics: bool | None = None
    youtube_shorts_tag: bool | None = None
    delete_uploads_when_done: bool | None = None
    watch_enabled: bool | None = None
    watch_folder: str | None = None


def build_platforms(settings: Settings, db: Database) -> dict[str, Platform]:
    return {
        "instagram": Instagram(settings, db),
        "youtube": YouTube(settings, db),
        "tiktok": TikTok(settings, db),
    }


def create_app(settings: Settings | None = None, db: Database | None = None,
               platforms: dict[str, Platform] | None = None, start_scheduler: bool = True,
               start_watcher: bool | None = None) -> FastAPI:
    settings = settings or load_settings()
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    db = db or Database(settings.db_path)
    platforms = platforms or build_platforms(settings, db)
    publisher = Publisher(db, platforms)
    scheduler = Scheduler(publisher)

    def watch_folder() -> Path:
        """Carpeta vigilada: la de Ajustes; si está vacía, la de .env (o la de por defecto)."""
        chosen = str(db.get_settings().get("watch_folder") or "").strip().strip('"')
        return Path(os.path.expandvars(os.path.expanduser(chosen or settings.watch_folder)))

    def watched_folder_or_none() -> Path | None:
        return watch_folder() if db.get_settings().get("watch_enabled") else None

    watcher = FolderWatcher(db, watched_folder_or_none)
    if start_watcher is None:
        start_watcher = start_scheduler

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_scheduler:
            scheduler.start()
        if start_watcher:
            watcher.start()
        yield
        await watcher.stop()
        await scheduler.stop()
        for p in platforms.values():
            await p.aclose()

    app = FastAPI(title="Clip Uploader", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.platforms = platforms
    app.state.publisher = publisher
    app.state.scheduler = scheduler
    app.state.watcher = watcher

    def get_platform(name: str) -> Platform:
        if name not in platforms:
            raise HTTPException(404, "Red desconocida")
        return platforms[name]

    # --- interfaz ---
    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC / "index.html", headers=NO_CACHE)

    app.mount("/static", FreshStaticFiles(directory=STATIC), name="static")

    # --- estado general ---
    @app.get("/api/status")
    async def status():
        accounts = {}
        for name, p in platforms.items():
            acc = db.get_account(name)
            accounts[name] = {
                "label": p.label,
                "connected": bool(acc and acc.get("access_token")),
                "status": (acc or {}).get("status") if acc else "desconectada",
                "account_name": (acc or {}).get("account_name"),
                "expires_at": (acc or {}).get("expires_at"),
                "missing_credentials": p.missing_credentials(),
                "redirect_uri": settings.redirect_uri(name),
            }
        tools = {
            "ffprobe": bool(shutil.which(settings.ffprobe_path)),
            "cloudflared": bool(shutil.which(settings.cloudflared_path)),
        }
        current = db.get_settings()
        current["watch_folder_effective"] = str(watch_folder())
        current["watch_folder_default"] = settings.watch_folder
        return {"accounts": accounts, "tools": tools, "settings": current,
                "text_limits": TEXT_LIMITS}

    # --- OAuth ---
    @app.get("/auth/{name}/start", include_in_schema=False)
    async def auth_start(name: str):
        p = get_platform(name)
        missing = p.missing_credentials()
        if missing:
            return HTMLResponse(_page(f"Faltan claves de {p.label}: {', '.join(missing)}. "
                                      "Cargalas en la pantalla Cuentas."), status_code=400)
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(64)[:96] if p.uses_pkce else None
        db.save_oauth_state(state, name, verifier)
        return RedirectResponse(p.authorize_url(state, verifier))

    @app.get("/auth/{name}/callback", include_in_schema=False)
    async def auth_callback(name: str, request: Request):
        p = get_platform(name)
        q = request.query_params
        if q.get("error"):
            desc = q.get("error_description") or q.get("error_reason") or q.get("error")
            return HTMLResponse(_page(f"{p.label} no autorizó la conexión: {desc}"), status_code=400)
        saved = db.pop_oauth_state(q.get("state", ""), name)
        if not saved:
            return HTMLResponse(_page("El pedido de conexión venció o no es válido. Probá de nuevo."),
                                status_code=400)
        code = q.get("code")
        if not code:
            return HTMLResponse(_page(f"{p.label} no devolvió el código de autorización."), status_code=400)
        try:
            await p.exchange_code(code, saved.get("verifier"))
        except PlatformError as exc:
            return HTMLResponse(_page(f"No se pudo conectar {p.label}: {exc.message}"), status_code=400)
        return RedirectResponse(f"/#cuentas?conectada={name}", status_code=303)

    @app.post("/api/accounts/{name}/disconnect")
    async def disconnect(name: str):
        get_platform(name)
        db.delete_account(name)
        return {"ok": True}

    # --- claves de cada red (.env) ---
    def only_from_this_app(request: Request) -> None:
        """Las claves solo se ven y se cambian desde la app abierta en esta PC, no desde otra página web."""
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (urlsplit(f"//{host}").hostname not in ("localhost", "127.0.0.1", "::1")
                or (origin and urlsplit(origin).netloc != host)):
            raise HTTPException(403, "Las claves solo se pueden cambiar desde la app en esta PC.")

    @app.get("/api/credentials/{name}")
    async def get_credentials(name: str, request: Request):
        only_from_this_app(request)
        get_platform(name)
        return credentials_view(settings, name)

    @app.put("/api/credentials/{name}")
    async def put_credentials(name: str, body: CredentialsIn, request: Request):
        only_from_this_app(request)
        p = get_platform(name)
        try:
            changed = save_credentials(settings, name, body.values)
        except CredentialError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"No pude escribir el archivo .env: {exc}") from exc
        return {"changed": changed, "missing_credentials": p.missing_credentials()}

    # --- subir y validar ---
    @app.post("/api/uploads")
    async def upload(file: UploadFile = File(...)):
        original = Path(file.filename or "video.mp4").name
        ext = Path(original).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise HTTPException(400, f"Tipo de archivo no soportado ({ext or 'sin extensión'}). "
                                     "Usá MP4, MOV o WebM.")
        upload_id = f"{uuid.uuid4().hex}{ext}"
        dest = settings.uploads_dir / upload_id
        with open(dest, "wb") as out:
            while chunk := await file.read(4 * 1024 * 1024):
                out.write(chunk)
        try:
            validation = await asyncio.to_thread(validate_file, dest, settings.ffprobe_path)
        except ProbeError as exc:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, str(exc)) from exc
        return {"upload_id": upload_id, "filename": original, "validation": validation}

    def upload_path(upload_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{2,5}", upload_id):
            raise HTTPException(400, "Archivo inválido.")
        path = settings.uploads_dir / upload_id
        if not path.exists():
            raise HTTPException(404, "No encuentro el archivo subido. Volvé a elegirlo.")
        return path

    # --- miniatura de YouTube ---
    @app.get("/api/uploads/{upload_id}/frame")
    async def frame_preview(upload_id: str, t: float = 0.0):
        """Vista previa del cuadro del segundo `t` (JPEG chico) para el slider de la miniatura."""
        path = upload_path(upload_id)
        try:
            jpg = await asyncio.to_thread(extract_frame, path, t, settings.ffmpeg_path, 480)
        except ThumbnailError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

    @app.post("/api/thumbnails")
    async def upload_thumbnail(file: UploadFile = File(...)):
        """Imagen propia para la miniatura: JPG o PNG, hasta 50 MB."""
        data = await file.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(400, "La imagen pesa más de 50 MB, que es lo máximo que acepta YouTube.")
        kind = image_kind(data[:8])
        if not kind:
            raise HTTPException(400, "La miniatura tiene que ser una imagen JPG o PNG.")
        image_id = f"{uuid.uuid4().hex}.{kind}"
        (settings.uploads_dir / image_id).write_bytes(data)
        return {"image_id": image_id}

    def thumbnail_for(upload: Path, t: Target) -> str | None:
        """Prepara el archivo de la miniatura y devuelve su ruta (o None = la elige YouTube)."""
        if t.thumbnail_image:
            if not re.fullmatch(r"[0-9a-f]{32}\.(jpg|png)", t.thumbnail_image):
                raise HTTPException(400, "Miniatura inválida.")
            img = settings.uploads_dir / t.thumbnail_image
            if not img.exists():
                raise HTTPException(400, "No encuentro la imagen de la miniatura. Volvé a elegirla.")
            return str(img)
        if t.thumbnail_time is not None:
            out = settings.uploads_dir / f"{uuid.uuid4().hex}.jpg"
            try:
                extract_frame(upload, t.thumbnail_time, settings.ffmpeg_path, out=out)
            except ThumbnailError as exc:
                raise HTTPException(400, f"Miniatura: {exc}") from exc
            return str(out)
        return None

    # --- carpeta vigilada ---
    @app.get("/api/inbox")
    async def inbox():
        folder = watch_folder()
        enabled = bool(db.get_settings().get("watch_enabled"))
        return {"enabled": enabled, "folder": str(folder), "exists": folder.is_dir(),
                "error": watcher.last_error if enabled else None,
                "items": db.list_inbox() if enabled else []}

    def inbox_or_404(item_id: int) -> dict:
        item = db.get_inbox(item_id)
        if not item:
            raise HTTPException(404, "Ese clip ya no está en la lista.")
        return item

    @app.post("/api/inbox/{item_id}/use")
    async def inbox_use(item_id: int):
        """Copia el clip de la carpeta vigilada a data/uploads y lo valida: igual que si lo arrastraras."""
        item = inbox_or_404(item_id)
        src = Path(item["path"])
        if not src.exists():
            db.execute("DELETE FROM inbox WHERE id = ?", (item_id,))
            raise HTTPException(404, "El archivo ya no está en la carpeta (¿lo moviste o borraste?).")
        ext = src.suffix.lower()
        upload_id = f"{uuid.uuid4().hex}{ext}"
        dest = settings.uploads_dir / upload_id
        try:
            await asyncio.to_thread(shutil.copyfile, src, dest)
        except OSError as exc:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, f"No pude copiar el clip: {exc}") from exc
        try:
            validation = await asyncio.to_thread(validate_file, dest, settings.ffprobe_path)
        except ProbeError as exc:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, str(exc)) from exc
        return {"upload_id": upload_id, "filename": item["filename"], "validation": validation,
                "inbox_id": item_id, "suggested": await asyncio.to_thread(read_clip_text, src)}

    @app.post("/api/inbox/{item_id}/dismiss")
    async def inbox_dismiss(item_id: int):
        inbox_or_404(item_id)
        db.set_inbox_status(item_id, st.INBOX_DESCARTADO)
        return {"ok": True}

    @app.post("/api/inbox/dismiss-all")
    async def inbox_dismiss_all():
        items = db.list_inbox()
        for item in items:
            db.set_inbox_status(item["id"], st.INBOX_DESCARTADO)
        return {"dismissed": len(items)}

    @app.post("/api/inbox/scan")
    async def inbox_scan():
        """Revisa la carpeta ya mismo (sin esperar al próximo ciclo)."""
        await asyncio.to_thread(watcher.scan)
        return await inbox()

    @app.post("/api/inbox/open-folder")
    async def inbox_open_folder():
        folder = watch_folder()
        if not folder.is_dir():
            raise HTTPException(404, f"No encuentro la carpeta {folder}.")
        _open_in_file_manager(folder)
        return {"ok": True}

    # --- publicaciones ---
    def post_view(post: dict) -> dict:
        post = dict(post)
        post["jobs"] = db.jobs_for_post(post["id"])
        return post

    @app.post("/api/posts")
    async def create_post(body: NewPost):
        path = upload_path(body.upload_id)
        if not body.targets:
            raise HTTPException(400, "Elegí al menos una red.")
        for name, t in body.targets.items():
            if name not in PLATFORMS:
                raise HTTPException(400, f"Red desconocida: {name}")
            if len(t.text) > TEXT_LIMITS[name]:
                raise HTTPException(400, f"El texto para {platforms[name].label} supera "
                                         f"{TEXT_LIMITS[name]} caracteres.")
            if name == "youtube":
                if t.title and len(t.title) > 100:
                    raise HTTPException(400, "El título de YouTube supera 100 caracteres.")
                if t.privacy and t.privacy not in ("public", "unlisted", "private"):
                    raise HTTPException(400, "Visibilidad de YouTube inválida.")
        when = _parse_when(body.scheduled_at)
        validation = await asyncio.to_thread(validate_file, path, settings.ffprobe_path)
        targets = {k: v.model_dump() for k, v in body.targets.items()}
        if "youtube" in body.targets:
            targets["youtube"]["thumbnail"] = await asyncio.to_thread(
                thumbnail_for, path, body.targets["youtube"])
        post_id = publisher.create_post(
            path=str(path), filename=body.filename, base_text=body.base_text, validation=validation,
            targets=targets, scheduled_at=when)
        if body.inbox_id and db.get_inbox(body.inbox_id):
            db.set_inbox_status(body.inbox_id, st.INBOX_USADO, post_id)
        publisher.start_pending(post_id)
        return post_view(db.get_post(post_id))

    @app.get("/api/posts")
    async def list_posts(filter: str = "todas"):
        posts = [post_view(p) for p in db.list_posts()]
        if filter == "error":
            posts = [p for p in posts if any(j["status"] in (st.ERROR, st.REINTENTANDO) for j in p["jobs"])]
        elif filter == "programadas":
            posts = [p for p in posts if any(j["status"] == st.PROGRAMADO for j in p["jobs"])]
        return posts

    @app.get("/api/posts/{post_id}")
    async def get_post(post_id: int):
        post = db.get_post(post_id)
        if not post:
            raise HTTPException(404, "No existe esa publicación.")
        return post_view(post)

    @app.post("/api/posts/{post_id}/retry")
    async def retry(post_id: int):
        if not db.get_post(post_id):
            raise HTTPException(404, "No existe esa publicación.")
        return {"retried": publisher.retry(post_id)}

    def job_or_404(job_id: int) -> dict:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(404, "No existe ese trabajo.")
        return job

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel(job_id: int):
        job_or_404(job_id)
        try:
            publisher.cancel(job_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return db.get_job(job_id)

    @app.post("/api/jobs/{job_id}/reschedule")
    async def reschedule(job_id: int, body: Reschedule):
        job_or_404(job_id)
        when = _parse_when(body.scheduled_at)
        if not when:
            raise HTTPException(400, "Falta la fecha.")
        try:
            publisher.reschedule(job_id, when)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return db.get_job(job_id)

    @app.post("/api/jobs/{job_id}/resend")
    async def resend(job_id: int):
        job_or_404(job_id)
        try:
            publisher.resend_tiktok_draft(job_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return db.get_job(job_id)

    @app.post("/api/jobs/{job_id}/confirm")
    async def confirm(job_id: int):
        job_or_404(job_id)
        try:
            publisher.confirm_manual(job_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return db.get_job(job_id)

    # --- métricas ---
    @app.post("/api/jobs/{job_id}/metrics")
    async def job_metrics(job_id: int):
        job_or_404(job_id)
        try:
            return await publisher.refresh_metrics(job_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/posts/{post_id}/metrics")
    async def post_metrics(post_id: int):
        if not db.get_post(post_id):
            raise HTTPException(404, "No existe esa publicación.")
        return await publisher.refresh_post_metrics(post_id)

    @app.post("/api/jobs/{job_id}/link")
    async def link_job(job_id: int, body: LinkIn):
        job_or_404(job_id)
        try:
            return await publisher.link_tiktok(job_id, body.link)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except PlatformError as exc:
            raise HTTPException(400, exc.message) from exc

    @app.post("/api/jobs/{job_id}/open-folder")
    async def open_folder(job_id: int):
        job = job_or_404(job_id)
        folder = settings.manual_dir / f"publicacion-{job['post_id']}"
        if not folder.exists():
            raise HTTPException(404, "La carpeta no existe.")
        _open_in_file_manager(folder)
        return {"ok": True, "folder": str(folder)}

    # --- plantillas de texto ---
    def clean_template(body: TemplateIn) -> tuple[str, str]:
        name, text = body.name.strip(), body.text.strip()
        if not name:
            raise HTTPException(400, "Ponele un nombre a la plantilla.")
        if len(name) > 60:
            raise HTTPException(400, "El nombre de la plantilla supera 60 caracteres.")
        if not text:
            raise HTTPException(400, "La plantilla no tiene texto.")
        if len(text) > max(TEXT_LIMITS.values()):
            raise HTTPException(400, f"El texto de la plantilla supera {max(TEXT_LIMITS.values())} caracteres.")
        return name, text

    def template_or_404(template_id: int) -> dict:
        tpl = db.get_template(template_id)
        if not tpl:
            raise HTTPException(404, "No existe esa plantilla.")
        return tpl

    @app.get("/api/templates")
    async def list_templates():
        return db.list_templates()

    @app.post("/api/templates")
    async def create_template(body: TemplateIn):
        return db.get_template(db.create_template(*clean_template(body)))

    @app.put("/api/templates/{template_id}")
    async def update_template(template_id: int, body: TemplateIn):
        template_or_404(template_id)
        db.update_template(template_id, *clean_template(body))
        return db.get_template(template_id)

    @app.delete("/api/templates/{template_id}")
    async def delete_template(template_id: int):
        template_or_404(template_id)
        db.delete_template(template_id)
        return {"ok": True}

    # --- ajustes ---
    @app.get("/api/settings")
    async def get_settings():
        return db.get_settings()

    @app.put("/api/settings")
    async def put_settings(body: SettingsIn):
        data = body.model_dump(exclude_none=True)
        if "tiktok_mode" in data and data["tiktok_mode"] not in TIKTOK_MODES:
            raise HTTPException(400, "Modo de TikTok inválido.")
        if "watch_folder" in data:
            data["watch_folder"] = data["watch_folder"].strip().strip('"')
        for k, v in data.items():
            db.set_setting(k, v)
        out = db.get_settings()
        out["watch_folder_effective"] = str(watch_folder())
        return out

    return app


def _parse_when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = parse_iso(value)
    except ValueError as exc:
        raise HTTPException(400, "Fecha inválida.") from exc
    return dt


def _open_in_file_manager(folder: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(folder)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _page(message: str) -> str:
    from html import escape
    return (
        "<!doctype html><meta charset='utf-8'><title>Clip Uploader</title>"
        "<body style='font-family:system-ui;max-width:40rem;margin:4rem auto;line-height:1.5'>"
        f"<h2>Algo salió mal</h2><p>{escape(message)}</p><p><a href='/#cuentas'>Volver a Cuentas</a></p>"
    )


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    url = settings.base_url
    print(f"\n  Clip Uploader corriendo en {url}  (cerrá esta ventana o Ctrl+C para apagarla)\n")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, log_level="info")


