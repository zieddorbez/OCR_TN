"""Valeurs attendues d'une facture (`<fichier>.attendu.json`).

Seuls les champs PRÉSENTS dans le fichier sont évalués :
- clé absente          -> non évalué ;
- clé à `null`         -> le champ doit être absent de la facture ;
- `lignes_tva`         -> liste de {taux, base_ht?, montant_tva?} ; un attribut
                          absent de la ligne n'est pas évalué.
Clés de métadonnées (préfixe `_`) : `_etiquettes` (liste, pour ventiler les
résultats), `_societe_matricule` (matricule de la société destinataire).
Les valeurs passent par les mêmes validateurs que l'API (matricule normalisé,
montants au millime), donc « 1234567/A/P/M/000 » == « 1234567APM000 ».
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from ocr_contracts.identifiants import MatriculeInvalide, normaliser_matricule
from ocr_contracts.schemas import FactureValeurs
from ocr_contracts.schemas.facture import CHAMPS_SIMPLES, chemin_ligne_tva

EXTENSIONS_MIME = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heic",
    ".webp": "image/webp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
SUFFIXE = ".attendu.json"


class VeriteInvalide(ValueError):
    pass


@dataclass(slots=True)
class Verite:
    attendus: dict[str, Any]  # chemin -> valeur normalisée (None = doit être absent)
    # Taux du récapitulatif attendus (None : récapitulatif non évalué) ; un taux
    # lu en plus est compté « en trop ».
    taux: frozenset[Decimal] | None = None
    etiquettes: list[str] = field(default_factory=list)
    societe_matricule: str | None = None


def charger_verite(brut: dict[str, Any]) -> Verite:
    meta = {k: v for k, v in brut.items() if k.startswith("_")}
    donnees = {k: v for k, v in brut.items() if not k.startswith("_")}
    inconnus = set(donnees) - set(CHAMPS_SIMPLES) - {"lignes_tva", "devise"}
    if inconnus:
        raise VeriteInvalide(f"champs inconnus : {sorted(inconnus)}")
    lignes = donnees.get("lignes_tva") or []
    # Valider avec le modèle de l'API (normalisation), en complétant les trous.
    complet = {
        **{k: v for k, v in donnees.items() if k != "lignes_tva"},
        "lignes_tva": [{"base_ht": None, "montant_tva": None, **ligne} for ligne in lignes],
    }
    try:
        valeurs = FactureValeurs.model_validate(complet)
    except ValueError as e:
        raise VeriteInvalide(str(e)) from e

    normalisees = dict(valeurs.iter_valeurs())
    attendus: dict[str, Any] = {}
    for k in donnees:
        if k in CHAMPS_SIMPLES:
            attendus[k] = normalisees.get(k)
    for brute, ligne in zip(lignes, valeurs.lignes_tva, strict=True):
        attendus[chemin_ligne_tva(ligne.taux, "taux")] = ligne.taux
        for attribut in ("base_ht", "montant_tva"):
            if attribut in brute:
                attendus[chemin_ligne_tva(ligne.taux, attribut)] = getattr(ligne, attribut)
    taux = frozenset(ligne.taux for ligne in valeurs.lignes_tva) if "lignes_tva" in donnees else None

    etiquettes = meta.get("_etiquettes") or []
    if not isinstance(etiquettes, list) or not all(isinstance(e, str) for e in etiquettes):
        raise VeriteInvalide("_etiquettes doit être une liste de chaînes")
    societe = meta.get("_societe_matricule")
    if societe:
        try:
            societe = normaliser_matricule(societe)
        except MatriculeInvalide as e:
            raise VeriteInvalide(f"_societe_matricule : {e}") from e
    return Verite(attendus, taux, etiquettes, societe)


@dataclass(slots=True)
class Piece:
    fichier: Path
    mime: str
    verite: Verite


def parcourir_corpus(dossier: Path) -> tuple[list[Piece], list[str]]:
    """Pièces évaluables + avertissements (fichier sans vérité, JSON invalide…)."""
    pieces: list[Piece] = []
    avertissements: list[str] = []
    for f in sorted(dossier.rglob("*")):
        if not f.is_file() or f.name.endswith(SUFFIXE) or f.name.startswith("."):
            continue
        mime = EXTENSIONS_MIME.get(f.suffix.lower())
        if mime is None:
            continue
        v = f.with_name(f.name + SUFFIXE)
        if not v.exists():
            avertissements.append(f"{f.relative_to(dossier)} : pas de {v.name}, ignoré")
            continue
        try:
            verite = charger_verite(json.loads(v.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, VeriteInvalide) as e:
            avertissements.append(f"{v.relative_to(dossier)} : {e}")
            continue
        pieces.append(Piece(f, mime, verite))
    return pieces, avertissements
