"""Couche PostgreSQL du module OCR (extra `ocr-contracts[db]`).

Tout vit dans le schéma `ocr`, avec sa propre table de version Alembic
(`ocr.alembic_version`) : le module se migre indépendamment de l'application.
"""

from ocr_contracts.db.base import SCHEMA, Base
from ocr_contracts.db.models import FournisseurModele, OcrDocument, OcrPage, ParametreFiscal

__all__ = ["SCHEMA", "Base", "FournisseurModele", "OcrDocument", "OcrPage", "ParametreFiscal"]
