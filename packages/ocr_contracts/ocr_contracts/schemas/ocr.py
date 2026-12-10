"""Résultat brut de l'OCR (colonne JSONB `raw_ocr`) : tout ce qu'a lu le moteur,
avec coordonnées, pour l'audit, le retraitement et l'apprentissage."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ocr_contracts.enums import Ecriture, SourceTexte
from ocr_contracts.schemas.commun import BBox


class BlocOCR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texte: str
    confiance: float = Field(ge=0, le=1)
    bbox: BBox
    # Quadrilatère (4 points relatifs) : utile pour le texte incliné.
    polygone: list[tuple[float, float]] | None = Field(default=None, min_length=4, max_length=4)
    ecriture: Ecriture = Ecriture.LATIN
    ligne: int | None = Field(default=None, ge=0, description="Index de ligne après regroupement")


class PageOCR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numero: int = Field(ge=1)
    largeur_px: int = Field(gt=0)
    hauteur_px: int = Field(gt=0)
    dpi: int = Field(gt=0)
    angle_redressement: float = Field(default=0.0, description="Degrés appliqués (deskew)")
    source: SourceTexte
    blocs: list[BlocOCR] = Field(default_factory=list)


class InfoMoteur(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paddleocr: str | None = None
    modeles: dict[str, str] = Field(default_factory=dict, description="langue -> modèle rec")
    pretraitements: list[str] = Field(default_factory=list)


class ResultatOCRBrut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_version: int = Field(ge=1)
    pages: list[PageOCR]
    duree_ms: int = Field(ge=0)
    moteur: InfoMoteur = Field(default_factory=InfoMoteur)
