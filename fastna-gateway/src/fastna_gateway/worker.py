"""Background thread that drains the queue."""

from __future__ import annotations

import logging
import threading

from .service import Gateway

log = logging.getLogger("fastna_gateway")


class Worker(threading.Thread):
    def __init__(self, gateway: Gateway, idle_seconds: float = 0.5):
        super().__init__(name="gateway-worker", daemon=True)
        self._gateway = gateway
        self._idle = idle_seconds
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                worked = self._gateway.process_once()
            except (
                Exception
            ):  # keep serving; the batch's records stay in flight until restart recovery
                log.exception("worker error")
                worked = False
            if not worked:
                self._stop_event.wait(self._idle)

    def stop(self) -> None:
        self._stop_event.set()
        self.join(timeout=5)
