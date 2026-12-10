"""Convention de nommage des objets dans le bucket.

Préfixe par société : permet des politiques IAM / de rétention par tenant et
une suppression simple (droit à l'effacement, fin de contrat).
"""

from __future__ import annotations

from uuid import UUID

_ALLOWED_EXT = {"pdf", "jpg", "jpeg", "png", "webp", "tif", "tiff", "heic"}


def _prefix(societe_id: UUID, document_id: UUID) -> str:
    return f"societes/{societe_id}/documents/{document_id}"


def original_key(societe_id: UUID, document_id: UUID, extension: str) -> str:
    ext = extension.lower().lstrip(".")
    if ext not in _ALLOWED_EXT:
        raise ValueError(f"Extension non autorisée : {extension!r}")
    return f"{_prefix(societe_id, document_id)}/original.{ext}"


def page_image_key(societe_id: UUID, document_id: UUID, page_number: int) -> str:
    """Image de page redressée (JPEG couleur), affichée dans l'écran de validation."""
    if page_number < 1:
        raise ValueError("page_number commence à 1")
    return f"{_prefix(societe_id, document_id)}/pages/{page_number:03d}.jpg"


def document_prefix(societe_id: UUID, document_id: UUID) -> str:
    return _prefix(societe_id, document_id) + "/"
