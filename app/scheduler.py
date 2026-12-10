"""Scheduler: un loop que cada pocos segundos busca trabajos programados cuya hora ya llegó y los dispara.

Al arrancar la app corre una vez enseguida: así, los trabajos que vencieron mientras la app estaba
apagada salen apenas la abrís (y quedan marcados como "salió tarde").
"""
from __future__ import annotations

import asyncio
import logging

from app.service import Publisher

log = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, publisher: Publisher, interval: float = 15.0):
        self.publisher = publisher
        self.interval = interval
        self._task: asyncio.Task | None = None

    def startup(self) -> None:
        self.publisher.recover_interrupted()
        self.publisher.run_due()

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                self.publisher.run_due()
            except Exception:  # pragma: no cover
                log.exception("scheduler: error al buscar trabajos vencidos")

    def start(self) -> None:
        self.startup()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
