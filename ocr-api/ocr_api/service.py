"""Logique métier de l'API (revalidation, zones à apprendre, vérification du fichier)."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, date, datetime
from typing import Any

from ocr_contracts.db.models import OcrDocument
from ocr_contracts.db.requetes import contexte_fiscal, select_doublon, select_parametres_en_vigueur
from ocr_contracts.schemas import BBox, FactureValeurs, ResultatValidation
from ocr_contracts.validation import ContexteValidation, valider_correction
from sqlalchemy.ext.asyncio import AsyncSession

from ocr_api.dependances import ContexteRequete

# Signatures des formats acceptés (contrôle du dépôt via l'API).
SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "application/pdf": (b"%PDF-",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/tiff": (b"II*\x00", b"MM\x00*"),
}


def maintenant() -> datetime:
    return datetime.now(UTC)


def signature_valide(mime: str, debut: bytes) -> bool:
    if mime == "image/webp":
        return debut[:4] == b"RIFF" and debut[8:12] == b"WEBP"
    if mime == "image/heic":
        return debut[4:8] == b"ftyp"
    return any(debut.startswith(sig) for sig in SIGNATURES.get(mime, ()))


def sha256_b64(sha256_hex: str) -> str:
    return base64.b64encode(bytes.fromhex(sha256_hex)).decode()


def hash_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def revalider(
    session: AsyncSession, doc: OcrDocument, valeurs: FactureValeurs, ctx: ContexteRequete
) -> ResultatValidation:
    """Mêmes règles que le worker, sur les valeurs saisies par le comptable
    (sans règles de confiance : un humain a relu)."""
    aujourd_hui = maintenant().date()
    jour: date = valeurs.date_facture or aujourd_hui
    parametres = (await session.execute(select_parametres_en_vigueur(jour))).scalars().all()
    doublon = None
    if valeurs.fournisseur_matricule and valeurs.numero_facture:
        doublon = (
            await session.execute(
                select_doublon(
                    doc.societe_id, valeurs.fournisseur_matricule, valeurs.numero_facture, doc.id
                )
            )
        ).scalar_one_or_none()
    return valider_correction(
        valeurs,
        ContexteValidation(
            fiscal=contexte_fiscal(parametres),
            matricule_societe=ctx.societe_matricule,
            doublon_de=doublon,
            aujourd_hui=aujourd_hui,
        ),
    )


def appliquer_denormalisation(doc: OcrDocument, valeurs: FactureValeurs) -> None:
    doc.fournisseur_matricule = valeurs.fournisseur_matricule
    doc.numero_facture = valeurs.numero_facture
    doc.date_facture = valeurs.date_facture
    doc.total_ttc = valeurs.total_ttc


def zones_a_apprendre(
    doc: OcrDocument, valeurs: FactureValeurs, zones_manuelles: dict[str, BBox]
) -> dict[str, BBox]:
    """Zones de la facture validée, pour la mémoire fournisseur.

    - zone désignée à la main par le comptable : prioritaire ;
    - sinon zone de l'extraction, SEULEMENT si la valeur extraite est restée
      la valeur validée (confirmation) ; une valeur corrigée sans zone
      désignée n'apprend rien (l'ancienne zone était fausse).
    """
    finales: dict[str, Any] = dict(valeurs.iter_valeurs())
    zones: dict[str, BBox] = {}
    if doc.extraction is not None:
        for chemin, champ in doc.extraction.iter_champs():
            if champ.bbox is not None and chemin in finales and finales[chemin] == champ.valeur:
                zones[chemin] = champ.bbox
    for chemin, bbox in zones_manuelles.items():
        if chemin in finales:
            zones[chemin] = bbox
    return zones
