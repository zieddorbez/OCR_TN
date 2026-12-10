"""Application Celery du worker OCR.

Réglages pensés pour des tâches longues, gourmandes en CPU, et un déploiement
élastique dans le cloud (réplicas arrêtés à tout moment par l'autoscaler) :

- `task_acks_late` + `task_reject_on_worker_lost` : une tâche n'est acquittée
  qu'une fois terminée ; si le conteneur meurt, elle est re-livrée.
  => les tâches DOIVENT être idempotentes (garde sur le statut en base).
- `worker_prefetch_multiplier=1` : un process ne réserve qu'une tâche à la
  fois ; les autres restent dans Redis, visibles par l'autoscaler.
- Résultats ignorés : l'état et le résultat vivent dans PostgreSQL.
"""

from __future__ import annotations

import logging
import ssl
from typing import ClassVar

from celery import Celery, bootsteps
from celery.signals import (
    setup_logging,
    worker_process_init,
    worker_ready,
    worker_shutdown,
    worker_shutting_down,
)
from kombu import Queue
from ocr_contracts.tasks import QUEUE_OCR

from ocr_worker import probes, runtime
from ocr_worker.config import get_settings
from ocr_worker.logging_setup import configure_logging
from ocr_worker.ocr import engine as _engine  # noqa: F401  (enregistre le préchargement)

settings = get_settings()
log = logging.getLogger(__name__)

app = Celery("ocr_worker", broker=settings.broker_url, include=["ocr_worker.tasks"])

app.conf.update(
    task_default_queue=QUEUE_OCR,
    task_queues=(Queue(QUEUE_OCR, routing_key=QUEUE_OCR),),
    task_create_missing_queues=False,
    task_serializer="json",
    accept_content=["json"],
    # Les résultats métier vont dans PostgreSQL ; le backend Redis ne sert
    # qu'au smoke test `ocr.ping` (seule tâche qui ne l'ignore pas).
    task_ignore_result=True,
    result_backend=settings.broker_url,
    result_expires=600,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_acks_on_failure_or_timeout=True,
    task_soft_time_limit=settings.task_soft_time_limit,
    task_time_limit=settings.task_time_limit,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=settings.max_tasks_per_child,
    worker_max_memory_per_child=settings.max_memory_per_child_kb,
    worker_hijack_root_logger=False,
    worker_send_task_events=False,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    broker_connection_retry_on_startup=True,
    broker_pool_limit=4,
    broker_transport_options={
        "visibility_timeout": settings.visibility_timeout_s,
        "socket_keepalive": True,
        "health_check_interval": 30,
        "retry_on_timeout": True,
    },
    enable_utc=True,
    timezone="Africa/Tunis",
)

if settings.broker_url.startswith("rediss://"):
    app.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    app.conf.redis_backend_use_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED}


@setup_logging.connect
def _setup_logging(**_: object) -> None:
    configure_logging(settings)


@worker_process_init.connect
def _init_child(**_: object) -> None:
    from ocr_worker.db import reset_engine

    reset_engine()
    runtime.init_process(settings)


@worker_ready.connect
def _ready(**_: object) -> None:
    probes.touch(settings.heartbeat_file)
    probes.touch(settings.ready_file)
    log.info("worker prêt", extra={"queue": QUEUE_OCR})


@worker_shutting_down.connect
def _shutting_down(sig: str = "", how: str = "", **_: object) -> None:
    # Dès la réception du SIGTERM : le réplica n'est plus « prêt » pendant que
    # les tâches en cours se terminent (warm shutdown).
    probes.remove(settings.ready_file)
    log.info("arrêt du worker demandé", extra={"signal": sig, "mode": how})


@worker_shutdown.connect
def _shutdown(**_: object) -> None:
    probes.remove(settings.ready_file)
    probes.remove(settings.heartbeat_file)


class HeartbeatStep(bootsteps.StartStopStep):
    """Écrit un battement depuis la boucle principale du worker."""

    requires: ClassVar[set[str]] = {"celery.worker.components:Timer"}

    def __init__(self, worker: object, **kwargs: object) -> None:
        super().__init__(worker, **kwargs)
        self._tref = None

    def start(self, worker) -> None:  # type: ignore[no-untyped-def]
        self._tref = worker.timer.call_repeatedly(
            settings.heartbeat_interval_s, probes.touch, (settings.heartbeat_file,), priority=10
        )

    def stop(self, worker) -> None:  # type: ignore[no-untyped-def]
        if self._tref is not None:
            self._tref.cancel()


app.steps["worker"].add(HeartbeatStep)
