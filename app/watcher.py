"""Carpeta vigilada: cada pocos segundos mira una carpeta y anota los clips nuevos.

Cómo decide que un clip "está listo":
1. Tiene extensión de video (mp4, mov, m4v, webm) y no es un archivo oculto o temporal.
2. Su tamaño y su fecha de modificación no cambiaron durante `stable_seconds` (o sea: el editor
   o la copia terminó de escribirlo).
3. Se puede abrir (en Windows, además, nadie lo tiene tomado para escribir).

Los clips detectados quedan en la tabla `inbox` como "nuevo". La app NO publica nada sola:
solo los muestra en "Nueva publicación" para que elijas uno y escribas el texto.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable

from app.db import Database

log = logging.getLogger(__name__)

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
# Archivos que dejan los editores/descargas mientras escriben
TEMP_SUFFIXES = (".part", ".tmp", ".crdownload", ".partial")


def is_candidate(name: str) -> bool:
    low = name.lower()
    if low.startswith((".", "~", "~$")) or low.endswith(TEMP_SUFFIXES):
        return False
    return Path(low).suffix in VIDEO_EXT


def file_is_free(path: Path) -> bool:
    """True si el archivo se puede abrir y (en Windows) ningún programa lo tiene abierto para escribir."""
    try:
        with open(path, "rb") as fh:
            fh.read(1)
        if sys.platform.startswith("win"):
            # Truco de Windows: renombrar un archivo a sí mismo falla si otro programa lo tiene abierto.
            os.replace(path, path)
    except OSError:
        return False
    return True


class FolderWatcher:
    def __init__(self, db: Database, get_folder: Callable[[], Path | None],
                 interval: float = 3.0, stable_seconds: float = 4.0,
                 clock: Callable[[], float] = time.monotonic):
        self.db = db
        self.get_folder = get_folder
        self.interval = interval
        self.stable_seconds = stable_seconds
        self.clock = clock
        # ruta -> (tamaño, mtime, desde cuándo está igual)
        self._pending: dict[str, tuple[int, float, float]] = {}
        self._task: asyncio.Task | None = None
        self.last_error: str | None = None

    def scan(self) -> list[int]:
        """Revisa la carpeta una vez. Devuelve los ids de clips que se anotaron como nuevos ahora."""
        folder = self.get_folder()
        if folder is None:
            self.last_error = None
            self._pending.clear()
            return []
        if not folder.is_dir():
            self.last_error = f"No encuentro la carpeta {folder}"
            self._pending.clear()
            return []
        self.last_error = None
        now = self.clock()
        added: list[int] = []
        seen: set[str] = set()
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            self.last_error = f"No puedo leer la carpeta {folder}: {exc}"
            return []
        for entry in entries:
            try:
                if not entry.is_file() or not is_candidate(entry.name):
                    continue
                st = entry.stat()
            except OSError:
                continue
            key = entry.path
            seen.add(key)
            sig = (st.st_size, st.st_mtime)
            if self.db.inbox_known(key, st.st_size, st.st_mtime):
                self._pending.pop(key, None)
                continue
            prev = self._pending.get(key)
            if prev is None or (prev[0], prev[1]) != sig:
                self._pending[key] = (st.st_size, st.st_mtime, now)  # cambió: arranca de nuevo la espera
                continue
            if st.st_size == 0 or now - prev[2] < self.stable_seconds:
                continue
            if not file_is_free(Path(key)):
                continue
            item_id = self.db.add_inbox(key, entry.name, st.st_size, st.st_mtime)
            self._pending.pop(key, None)
            if item_id:
                added.append(item_id)
                log.info("carpeta vigilada: clip nuevo %s", entry.name)
        for key in list(self._pending):
            if key not in seen:
                del self._pending[key]
        self.db.forget_missing_inbox()
        return added

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.scan)
            except Exception:  # pragma: no cover
                log.exception("carpeta vigilada: error al revisar")
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
