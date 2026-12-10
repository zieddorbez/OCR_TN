"""Envoi des tâches au worker, par NOM (l'API n'importe pas le code du worker)."""

from __future__ import annotations

import ssl
from typing import Any, Protocol

from anyio import to_thread
from celery import Celery
from ocr_contracts.tasks import QUEUE_OCR


class EnvoiTaches(Protocol):
    async def envoyer(self, nom: str, charge: dict[str, Any]) -> None: ...


class EnvoiCelery:
    def __init__(self, broker_url: str) -> None:
        self._app = Celery("ocr_api", broker=broker_url, set_as_current=False)
        self._app.conf.update(
            task_ignore_result=True,
            broker_connection_retry_on_startup=True,
            broker_transport_options={"max_retries": 3, "interval_start": 0.2, "interval_step": 0.5},
        )
        if broker_url.startswith("rediss://"):
            self._app.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

    async def envoyer(self, nom: str, charge: dict[str, Any]) -> None:
        # Réseau (Redis) : hors de la boucle d'événements.
        await to_thread.run_sync(
            lambda: self._app.send_task(nom, args=[charge], queue=QUEUE_OCR, retry=True)
        )

    def fermer(self) -> None:
        self._app.close()
