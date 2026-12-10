"""Schémas Pydantic v2 du module OCR."""

from ocr_contracts.schemas.commun import BBox, Champ
from ocr_contracts.schemas.facture import (
    CHAMPS_CRITIQUES,
    CheminChamp,
    FactureExtraite,
    FactureValeurs,
    LigneTVA,
    LigneTVAExtraite,
)
from ocr_contracts.schemas.fournisseur import ProfilFournisseur, ZoneModele, ZonesModele
from ocr_contracts.schemas.ocr import BlocOCR, InfoMoteur, PageOCR, ResultatOCRBrut
from ocr_contracts.schemas.validation import Anomalie, ResultatValidation

__all__ = [
    "CHAMPS_CRITIQUES",
    "Anomalie",
    "BBox",
    "BlocOCR",
    "Champ",
    "CheminChamp",
    "FactureExtraite",
    "FactureValeurs",
    "InfoMoteur",
    "LigneTVA",
    "LigneTVAExtraite",
    "PageOCR",
    "ProfilFournisseur",
    "ResultatOCRBrut",
    "ResultatValidation",
    "ZoneModele",
    "ZonesModele",
]
