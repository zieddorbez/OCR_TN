"""Noms de files / tâches Celery et charges utiles.

L'API principale n'importe PAS le code du worker : elle envoie les tâches par
leur nom :
    celery_app.send_task(TASK_PROCESS_DOCUMENT, kwargs=payload.model_dump(mode="json"))
Ce module est donc la seule source de vérité du contrat de file d'attente.
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ocr_contracts.schemas.commun import BBox

QUEUE_OCR: Final = "ocr"

TASK_PING: Final = "ocr.ping"
TASK_PROCESS_DOCUMENT: Final = "ocr.process_document"
TASK_APPRENDRE_CORRECTION: Final = "ocr.apprendre_correction"

# Incrémenté à chaque évolution incompatible du pipeline : permet de savoir
# avec quelle version un document a été traité, et de le retraiter.
PIPELINE_VERSION: Final = 1


class ProcessDocumentPayload(BaseModel):
    """Charge utile de `ocr.process_document`.

    Uniquement des identifiants : le fichier lui-même transite par le stockage
    objet (S3), jamais par le broker Redis.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: UUID
    societe_id: UUID
    storage_key: str = Field(min_length=1, max_length=1024)
    mime_type: str = Field(pattern=r"^(application/pdf|image/(jpeg|png|webp|tiff|heic))$")
    pipeline_version: int = PIPELINE_VERSION
    use_llm: bool = False
    # Matricule de la société destinataire (connu de l'API) : permet de
    # distinguer client / fournisseur et de détecter une facture mal adressée.
    societe_matricule: str | None = Field(default=None, pattern=r"^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$")


class ApprendreCorrectionPayload(BaseModel):
    """Envoyée par l'API après une correction validée par le comptable.

    `zones` : zones désignées à la main sur l'image (chemin de champ -> bbox),
    prioritaires sur les zones retrouvées automatiquement.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: UUID
    societe_id: UUID
    zones: dict[str, BBox] = Field(default_factory=dict)
