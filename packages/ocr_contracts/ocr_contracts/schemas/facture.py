"""Données d'une facture fournisseur tunisienne.

Deux formes du même contenu :

- `FactureValeurs` : valeurs seules. C'est ce que le comptable corrige
  (colonne `correction`) et ce qui part en comptabilité.
- `FactureExtraite` : chaque valeur est un `Champ` (confiance, source, bbox).
  C'est la sortie du pipeline (colonne `extraction`) et ce que l'écran de
  validation surligne.

Ces schémas valident la STRUCTURE (types, formats, millimes), pas la cohérence
comptable : une facture déséquilibrée doit pouvoir être stockée puis corrigée.
L'équation HT + FODEC + ΣTVA + timbre = TTC est contrôlée à l'étape 4.

Chemins de champ (`CheminChamp`) : nom du champ (`total_ttc`) ou, pour une
ligne de TVA, `lignes_tva.<taux>.<attribut>` (`lignes_tva.19.base_ht`). Ils
identifient un champ dans les anomalies, les corrections et la mémoire
fournisseur.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from ocr_contracts.enums import TypeDocument
from ocr_contracts.identifiants import MatriculeFiscal
from ocr_contracts.money import MontantPositif, Taux
from ocr_contracts.schemas.commun import Champ

_TexteCourt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
_NumeroFacture = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]

CHAMPS_SIMPLES: Final = (
    "type_document",
    "fournisseur_raison_sociale",
    "fournisseur_matricule",
    "fournisseur_rne",
    "client_matricule",
    "numero_facture",
    "date_facture",
    "date_echeance",
    "total_ht",
    "fodec",
    "total_tva",
    "droit_consommation",
    "timbre_fiscal",
    "total_ttc",
    "retenue_source_taux",
    "retenue_source_montant",
    "net_a_payer",
)

# Champs dont la confiance conditionne VALIDE_AUTO (en plus des lignes de TVA).
CHAMPS_CRITIQUES: Final = frozenset(
    {
        "fournisseur_matricule",
        "numero_facture",
        "date_facture",
        "total_ht",
        "fodec",
        "total_tva",
        "timbre_fiscal",
        "total_ttc",
    }
)

_ATTRIBUTS_LIGNE: Final = ("taux", "base_ht", "montant_tva")

CHEMIN_CHAMP_REGEX: Final = (
    r"^("
    + "|".join(CHAMPS_SIMPLES)
    + r"|lignes_tva\.\d{1,3}(\.\d{1,2})?\.(taux|base_ht|montant_tva))$"
)
CheminChamp = Annotated[str, StringConstraints(pattern=CHEMIN_CHAMP_REGEX)]


def cle_taux(taux: Decimal) -> str:
    """19.00 -> '19' ; 7.50 -> '7.5' ; 0 -> '0' (clé stable dans les chemins)."""
    texte = format(taux.normalize(), "f")
    return texte


def chemin_ligne_tva(taux: Decimal, attribut: str) -> str:
    if attribut not in _ATTRIBUTS_LIGNE:
        raise ValueError(f"attribut de ligne inconnu : {attribut}")
    return f"lignes_tva.{cle_taux(taux)}.{attribut}"


def _verifier_taux_uniques(taux: list[Decimal]) -> None:
    if len(taux) != len(set(taux)):
        raise ValueError("un même taux de TVA apparaît sur plusieurs lignes du récapitulatif")


# ---------------------------------------------------------------------------
# Valeurs seules
# ---------------------------------------------------------------------------


class LigneTVA(BaseModel):
    """Une ligne du récapitulatif TVA. Taux 0 = exonéré / suspendu."""

    model_config = ConfigDict(extra="forbid")

    taux: Taux
    base_ht: MontantPositif | None = None
    montant_tva: MontantPositif | None = None


class FactureValeurs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def iter_valeurs(self) -> Iterator[tuple[str, Any]]:
        """Valeurs présentes, par chemin de champ (même convention que
        `FactureExtraite.iter_champs`)."""
        for nom in CHAMPS_SIMPLES:
            valeur = getattr(self, nom)
            if valeur is not None:
                yield nom, valeur
        for ligne in self.lignes_tva:
            for attribut in _ATTRIBUTS_LIGNE:
                valeur = getattr(ligne, attribut)
                if valeur is not None:
                    yield chemin_ligne_tva(ligne.taux, attribut), valeur

    type_document: TypeDocument = TypeDocument.FACTURE
    devise: Literal["TND"] = "TND"

    fournisseur_raison_sociale: _TexteCourt | None = None
    fournisseur_matricule: MatriculeFiscal | None = None
    fournisseur_rne: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None
    ) = None
    client_matricule: MatriculeFiscal | None = Field(
        default=None, description="Matricule du destinataire : doit être celui de la société"
    )

    numero_facture: _NumeroFacture | None = None
    date_facture: date | None = None
    date_echeance: date | None = None

    lignes_tva: list[LigneTVA] = Field(default_factory=list, max_length=10)

    total_ht: MontantPositif | None = None
    fodec: MontantPositif | None = Field(
        default=None, description="1 % du HT, inclus dans la base TVA"
    )
    total_tva: MontantPositif | None = None
    droit_consommation: MontantPositif | None = None
    timbre_fiscal: MontantPositif | None = None
    total_ttc: MontantPositif | None = None

    # La retenue à la source n'entre PAS dans le TTC : net à payer = TTC − RS.
    retenue_source_taux: Taux | None = None
    retenue_source_montant: MontantPositif | None = None
    net_a_payer: MontantPositif | None = None

    @field_validator("lignes_tva")
    @classmethod
    def _taux_uniques(cls, lignes: list[LigneTVA]) -> list[LigneTVA]:
        _verifier_taux_uniques([ligne.taux for ligne in lignes])
        return sorted(lignes, key=lambda ligne: ligne.taux, reverse=True)


# ---------------------------------------------------------------------------
# Valeurs + provenance
# ---------------------------------------------------------------------------


class LigneTVAExtraite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    taux: Champ[Taux]
    base_ht: Champ[MontantPositif] | None = None
    montant_tva: Champ[MontantPositif] | None = None


class FactureExtraite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type_document: Champ[TypeDocument] | None = None
    devise: Literal["TND"] = "TND"

    fournisseur_raison_sociale: Champ[_TexteCourt] | None = None
    fournisseur_matricule: Champ[MatriculeFiscal] | None = None
    fournisseur_rne: Champ[str] | None = None
    client_matricule: Champ[MatriculeFiscal] | None = None

    numero_facture: Champ[_NumeroFacture] | None = None
    date_facture: Champ[date] | None = None
    date_echeance: Champ[date] | None = None

    lignes_tva: list[LigneTVAExtraite] = Field(default_factory=list, max_length=10)

    total_ht: Champ[MontantPositif] | None = None
    fodec: Champ[MontantPositif] | None = None
    total_tva: Champ[MontantPositif] | None = None
    droit_consommation: Champ[MontantPositif] | None = None
    timbre_fiscal: Champ[MontantPositif] | None = None
    total_ttc: Champ[MontantPositif] | None = None

    retenue_source_taux: Champ[Taux] | None = None
    retenue_source_montant: Champ[MontantPositif] | None = None
    net_a_payer: Champ[MontantPositif] | None = None

    @field_validator("lignes_tva")
    @classmethod
    def _taux_uniques(cls, lignes: list[LigneTVAExtraite]) -> list[LigneTVAExtraite]:
        _verifier_taux_uniques([ligne.taux.valeur for ligne in lignes])
        return sorted(lignes, key=lambda ligne: ligne.taux.valeur, reverse=True)

    def iter_champs(self) -> Iterator[tuple[str, Champ[Any]]]:
        """Tous les champs présents, avec leur chemin (pour l'UI et l'apprentissage)."""
        for nom in CHAMPS_SIMPLES:
            champ = getattr(self, nom)
            if champ is not None:
                yield nom, champ
        for ligne in self.lignes_tva:
            taux = ligne.taux.valeur
            for attribut in _ATTRIBUTS_LIGNE:
                champ = getattr(ligne, attribut)
                if champ is not None:
                    yield chemin_ligne_tva(taux, attribut), champ

    def confiance_min(self, critiques_seulement: bool = True) -> float | None:
        confiances = [
            champ.confiance
            for chemin, champ in self.iter_champs()
            if not critiques_seulement
            or chemin in CHAMPS_CRITIQUES
            or chemin.startswith("lignes_tva.")
        ]
        return min(confiances) if confiances else None

    def valeurs(self) -> FactureValeurs:
        """Projection sans provenance (point de départ du formulaire de correction)."""
        donnees: dict[str, Any] = {"devise": self.devise}
        for nom in CHAMPS_SIMPLES:
            champ = getattr(self, nom)
            if champ is not None:
                donnees[nom] = champ.valeur
        donnees["lignes_tva"] = [
            LigneTVA(
                taux=ligne.taux.valeur,
                base_ht=ligne.base_ht.valeur if ligne.base_ht else None,
                montant_tva=ligne.montant_tva.valeur if ligne.montant_tva else None,
            )
            for ligne in self.lignes_tva
        ]
        return FactureValeurs.model_validate(donnees)
