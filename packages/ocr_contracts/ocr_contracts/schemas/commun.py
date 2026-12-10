"""Briques communes : boîte englobante relative et champ extrait."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ocr_contracts.enums import SourceChamp

T = TypeVar("T")


class BBox(BaseModel):
    """Rectangle en coordonnées RELATIVES à la page (0 = haut/gauche, 1 = bas/droite).

    Relatives et non en pixels : indépendantes de la résolution (300 DPI au
    traitement, autre taille à l'affichage), donc réutilisables telles quelles
    par la mémoire fournisseur et par l'écran React (multiplier par la taille
    affichée). Ce sont des coordonnées, pas des montants : `float` est correct.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    page: int = Field(ge=1, description="Numéro de page, à partir de 1")
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordre(self) -> BBox:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("bbox vide ou inversée (x1 > x0 et y1 > y0 requis)")
        return self

    @property
    def largeur(self) -> float:
        return self.x1 - self.x0

    @property
    def hauteur(self) -> float:
        return self.y1 - self.y0

    @property
    def centre(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)

    def union(self, autre: BBox) -> BBox:
        if autre.page != self.page:
            raise ValueError("union de bbox sur des pages différentes")
        return BBox(
            page=self.page,
            x0=min(self.x0, autre.x0),
            y0=min(self.y0, autre.y0),
            x1=max(self.x1, autre.x1),
            y1=max(self.y1, autre.y1),
        )


class Champ(BaseModel, Generic[T]):
    """Valeur extraite + sa provenance : ce que l'écran de validation surligne."""

    model_config = ConfigDict(extra="forbid")

    valeur: T
    confiance: float = Field(ge=0, le=1, description="0..1 ; seuil VALIDE_AUTO : 0.85")
    source: SourceChamp
    bbox: BBox | None = Field(default=None, description="Zone de la VALEUR sur la page")
    texte_brut: str | None = Field(
        default=None, max_length=500, description="Texte OCR avant normalisation (audit)"
    )
