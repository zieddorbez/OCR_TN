"""Mémoire fournisseur : zones apprises à partir des corrections du comptable.

Principe : quand le comptable corrige un champ en désignant sa zone sur
l'image, on mémorise la zone (coordonnées relatives) pour ce fournisseur et
cette mise en page. Sur la facture suivante du même fournisseur, l'extracteur
lit d'abord ces zones (source MODELE_FOURNISSEUR).

Une ancre (libellé voisin, ex. « Total TTC ») est mémorisée quand elle existe :
on recale la zone par rapport à l'ancre, ce qui tolère les factures dont le
contenu se décale (nombre de lignes d'articles variable).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, RootModel, StringConstraints

from ocr_contracts.money import Taux
from ocr_contracts.schemas.commun import BBox
from ocr_contracts.schemas.facture import CHEMIN_CHAMP_REGEX


class ZoneModele(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bbox: BBox = Field(description="Zone de la valeur, coordonnées relatives")
    ancre_texte: str | None = Field(default=None, max_length=120)
    ancre_bbox: BBox | None = None
    nb_confirmations: int = Field(
        default=1, ge=0, description="Lectures confirmées par le comptable"
    )
    nb_echecs: int = Field(default=0, ge=0, description="Lectures corrigées malgré la zone")


class ZonesModele(
    RootModel[dict[Annotated[str, StringConstraints(pattern=CHEMIN_CHAMP_REGEX)], ZoneModele]]
):
    """Chemin de champ -> zone apprise."""

    root: dict[Annotated[str, StringConstraints(pattern=CHEMIN_CHAMP_REGEX)], ZoneModele] = Field(
        default_factory=dict
    )


class ProfilFournisseur(BaseModel):
    """Habitudes fiscales observées : aident l'extraction et la validation."""

    model_config = ConfigDict(extra="forbid")

    fodec_applicable: bool | None = None
    taux_tva_habituels: list[Taux] = Field(default_factory=list)
    timbre_attendu: bool | None = None
    retenue_source_taux: Taux | None = None
