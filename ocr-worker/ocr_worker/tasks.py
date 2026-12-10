"""Tâches Celery (noms et charges utiles définis dans `ocr_contracts.tasks`).

Politique d'erreur de `ocr.process_document` :
- fichier illisible / non supporté (`DocumentIllisible`)  -> ERREUR, sans retry ;
- délai dépassé (soft time limit)                         -> ERREUR, sans retry ;
- incident transitoire (stockage, base, conflit de version) -> retry exponentiel
  (3 fois max), puis ERREUR ;
- bug inattendu                                            -> ERREUR + trace dans les logs.
Le message stocké en base reste neutre (pas de trace Python côté utilisateur).
"""

from __future__ import annotations

import logging
import os
import socket
from functools import cache
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from ocr_contracts.tasks import (
    TASK_APPRENDRE_CORRECTION,
    TASK_PING,
    TASK_PROCESS_DOCUMENT,
    ApprendreCorrectionPayload,
    ProcessDocumentPayload,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm.exc import StaleDataError

from ocr_worker import __version__
from ocr_worker.celery_app import app
from ocr_worker.config import get_settings
from ocr_worker.db import session_factory
from ocr_worker.preprocessing.source import DocumentIllisible
from ocr_worker.storage import get_storage
from ocr_worker.traitement import (
    Dependances,
    DocumentIntrouvable,
    apprendre_correction,
    marquer_erreur,
    traiter,
)

log = logging.getLogger(__name__)

TRANSITOIRES = (BotoCoreError, ClientError, OperationalError, StaleDataError, ConnectionError, TimeoutError)
MAX_RETRIES = 3


@cache
def _deps() -> Dependances:
    return Dependances(settings=get_settings(), storage=get_storage(), sessions=session_factory())


@app.task(name=TASK_PING, ignore_result=False, acks_late=False)
def ping() -> dict[str, str | int]:
    """Test de bout en bout de la file (utilisé par les smoke tests de déploiement)."""
    return {
        "status": "ok",
        "version": __version__,
        "host": socket.gethostname(),
        "pid": os.getpid(),
    }


@app.task(name=TASK_PROCESS_DOCUMENT, bind=True, max_retries=MAX_RETRIES)
def process_document(self: Task, payload: dict[str, Any]) -> dict[str, Any]:
    p = ProcessDocumentPayload.model_validate(payload)
    deps = _deps()
    contexte = {"document_id": str(p.document_id), "societe_id": str(p.societe_id),
                "tentative": self.request.retries + 1}
    try:
        return traiter(p, deps)
    except DocumentIntrouvable:
        log.warning("document introuvable (supprimé ?)", extra=contexte)
        return {"document_id": str(p.document_id), "introuvable": True}
    except DocumentIllisible as exc:
        log.info("document illisible", extra={**contexte, "raison": str(exc)})
        marquer_erreur(p, deps, f"Document illisible : {exc}")
        return {"document_id": str(p.document_id), "statut": "ERREUR"}
    except SoftTimeLimitExceeded:
        log.warning("délai de traitement dépassé", extra=contexte)
        marquer_erreur(p, deps, "Délai de traitement dépassé (document trop long ou trop lourd)")
        return {"document_id": str(p.document_id), "statut": "ERREUR"}
    except TRANSITOIRES as exc:
        if self.request.retries >= MAX_RETRIES:
            log.error("échec après retries", extra={**contexte, "erreur": type(exc).__name__})
            marquer_erreur(p, deps, "Erreur technique temporaire persistante, relancez le traitement")
            return {"document_id": str(p.document_id), "statut": "ERREUR"}
        delai = 15 * 2**self.request.retries  # 15 s, 30 s, 60 s
        log.warning("erreur transitoire, nouvel essai",
                    extra={**contexte, "erreur": type(exc).__name__, "dans_s": delai})
        raise self.retry(exc=exc, countdown=delai) from exc
    except Exception:
        log.exception("erreur inattendue", extra=contexte)
        marquer_erreur(p, deps, "Erreur interne du traitement OCR")
        return {"document_id": str(p.document_id), "statut": "ERREUR"}


@app.task(name=TASK_APPRENDRE_CORRECTION, bind=True, max_retries=MAX_RETRIES)
def apprendre(self: Task, payload: dict[str, Any]) -> dict[str, Any]:
    p = ApprendreCorrectionPayload.model_validate(payload)
    try:
        return apprendre_correction(p, _deps())
    except DocumentIntrouvable:
        return {"appris": False, "raison": "document introuvable"}
    except TRANSITOIRES as exc:
        raise self.retry(exc=exc, countdown=10 * 2**self.request.retries) from exc
