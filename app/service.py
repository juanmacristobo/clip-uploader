"""Lógica de publicación: crear publicaciones, ejecutar trabajos, reintentar, cancelar y reprogramar.

Vocabulario:
- **Publicación (post):** un clip + su texto. Tiene un trabajo por cada red elegida.
- **Trabajo (job):** "publicar este clip en esta red". Pasa por los estados
  pendiente/programado → subiendo → procesando → publicado | borrador_enviado | listo_para_subir | error.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from pathlib import Path

from app import db as st
from app.db import Database, iso, now_utc, parse_iso
from app.platforms.base import Platform, PlatformError, PublishResult

log = logging.getLogger(__name__)

PLATFORMS = ("instagram", "youtube", "tiktok")
LATE_GRACE = timedelta(minutes=2)  # más tarde que esto = "salió tarde"


class Publisher:
    def __init__(self, db: Database, platforms: dict[str, Platform]):
        self.db = db
        self.platforms = platforms
        self.tasks: set[asyncio.Task] = set()

    # --- crear ---
    def create_post(self, *, path: str, filename: str, base_text: str, validation: dict,
                    targets: dict[str, dict], scheduled_at: datetime | None) -> int:
        """`targets` = {red: {"text": ..., "title": ..., "privacy": ...}} solo con las redes elegidas."""
        if not targets:
            raise ValueError("Elegí al menos una red.")
        unknown = set(targets) - set(PLATFORMS)
        if unknown:
            raise ValueError(f"Red desconocida: {', '.join(sorted(unknown))}")
        sched = iso(scheduled_at) if scheduled_at and scheduled_at > now_utc() else None
        post_id = self.db.create_post(filename, path, base_text, sched, validation)
        for platform in PLATFORMS:
            if platform not in targets:
                continue
            t = targets[platform]
            # YouTube usa su propia programación (publishAt): se sube ya mismo.
            if sched and platform != "youtube":
                status, job_sched = st.PROGRAMADO, sched
            else:
                status, job_sched = st.PENDIENTE, None
            self.db.create_job(post_id, platform, status, t.get("text") or "",
                               title=t.get("title"), privacy=t.get("privacy"), scheduled_at=job_sched,
                               thumbnail=t.get("thumbnail"))
        return post_id

    def start_pending(self, post_id: int) -> list[int]:
        ids = [j["id"] for j in self.db.jobs_for_post(post_id) if j["status"] == st.PENDIENTE]
        for job_id in ids:
            self.spawn(job_id)
        return ids

    # --- ejecutar ---
    def spawn(self, job_id: int) -> asyncio.Task:
        task = asyncio.create_task(self.run_job(job_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def wait_all(self) -> None:
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)

    async def run_job(self, job_id: int) -> None:
        if not self.db.claim_job(job_id):
            return  # ya lo tomó otro, o fue cancelado
        job = self.db.get_job(job_id)
        assert job
        post = self.db.get_post(job["post_id"])
        assert post
        platform = self.platforms[job["platform"]]
        scheduled = parse_iso(job.get("scheduled_at"))
        if scheduled and now_utc() - scheduled > LATE_GRACE:
            self.db.update_job(job_id, late=1)

        async def on_status(status: str) -> None:
            self.db.update_job(job_id, status=status)

        try:
            result: PublishResult = await platform.publish(job, post, on_status)
        except PlatformError as exc:
            log.warning("job %s (%s) falló: %s", job_id, job["platform"], exc.message)
            self.db.update_job(job_id, status=st.ERROR, error=exc.message, finished_at=iso(now_utc()))
        except Exception as exc:  # noqa: BLE001 - cualquier error queda visible en la interfaz
            log.exception("job %s (%s) error inesperado", job_id, job["platform"])
            self.db.update_job(job_id, status=st.ERROR,
                               error=f"Error inesperado en {platform.label}: {exc!r}"[:500],
                               finished_at=iso(now_utc()))
        else:
            self.db.update_job(job_id, status=result.status, url=result.url, note=result.note,
                               external_id=result.external_id, error=None, finished_at=iso(now_utc()))
        self.cleanup_upload(post["id"])

    def cleanup_upload(self, post_id: int) -> None:
        if not self.db.get_settings().get("delete_uploads_when_done"):
            return
        jobs = self.db.jobs_for_post(post_id)
        done = {st.PUBLICADO, st.BORRADOR_ENVIADO, st.LISTO_PARA_SUBIR, st.CANCELADO}
        if jobs and all(j["status"] in done for j in jobs):
            post = self.db.get_post(post_id)
            if post:
                Path(post["path"]).unlink(missing_ok=True)
            for j in jobs:
                if j.get("thumbnail"):
                    Path(j["thumbnail"]).unlink(missing_ok=True)

    # --- reintentar / cancelar / reprogramar ---
    def retry(self, post_id: int) -> list[int]:
        """Vuelve a ejecutar SOLO los trabajos con error."""
        ids = []
        for job in self.db.jobs_for_post(post_id):
            if job["status"] == st.ERROR:
                self.db.update_job(job["id"], scheduled_at=None, late=0)
                self.spawn(job["id"])
                ids.append(job["id"])
        return ids

    def cancel(self, job_id: int) -> None:
        job = self.db.get_job(job_id)
        if not job or job["status"] != st.PROGRAMADO:
            raise ValueError("Solo se puede cancelar un trabajo programado que todavía no empezó.")
        self.db.update_job(job_id, status=st.CANCELADO)

    def reschedule(self, job_id: int, when: datetime) -> None:
        job = self.db.get_job(job_id)
        if not job or job["status"] not in (st.PROGRAMADO, st.CANCELADO):
            raise ValueError("Solo se puede reprogramar un trabajo programado que todavía no empezó.")
        if when <= now_utc():
            raise ValueError("La nueva fecha tiene que ser en el futuro.")
        self.db.update_job(job_id, status=st.PROGRAMADO, scheduled_at=iso(when))

    def confirm_manual(self, job_id: int) -> None:
        job = self.db.get_job(job_id)
        if not job or job["status"] != st.LISTO_PARA_SUBIR:
            raise ValueError("Ese trabajo no está esperando subida manual.")
        self.db.update_job(job_id, status=st.PUBLICADO, note="Subido a mano (confirmado por vos).")

    # --- scheduler ---
    def run_due(self, now: datetime | None = None) -> list[int]:
        due = self.db.due_jobs(now or now_utc())
        for job in due:
            self.spawn(job["id"])
        return [j["id"] for j in due]

    def recover_interrupted(self) -> list[int]:
        """Si la app se cerró en medio de una subida, ese trabajo queda con error para reintentarlo."""
        ids = []
        for job in self.db.interrupted_jobs():
            self.db.update_job(job["id"], status=st.ERROR,
                               error="Se interrumpió porque la app se cerró. Tocá Reintentar.")
            ids.append(job["id"])
        return ids
