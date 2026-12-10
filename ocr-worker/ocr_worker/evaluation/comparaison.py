"""Comparaison champ par champ d'une facture extraite avec sa vérité."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from ocr_contracts.schemas import FactureExtraite
from ocr_contracts.schemas.facture import CHAMPS_CRITIQUES

from ocr_worker.evaluation.verite import Verite

Verdict = Literal["correct", "faux", "manquant", "en_trop"]
_LIGNE = re.compile(r"^lignes_tva\.([^.]+)\.")


@dataclass(slots=True, frozen=True)
class ResultatChamp:
    chemin: str
    verdict: Verdict
    attendu: str | None
    obtenu: str | None
    confiance: float | None
    source: str | None

    @property
    def critique(self) -> bool:
        return est_critique(self.chemin)


def est_critique(chemin: str) -> bool:
    return chemin in CHAMPS_CRITIQUES or chemin.startswith("lignes_tva.")


def _texte(v: Any) -> str | None:
    return None if v is None else (format(v, "f") if hasattr(v, "as_tuple") else str(v))


def _egal(chemin: str, attendu: Any, obtenu: Any) -> bool:
    if chemin == "fournisseur_raison_sociale":
        norm = lambda s: " ".join(str(s).casefold().split())
        return norm(attendu) == norm(obtenu)
    return attendu == obtenu


def comparer(verite: Verite, extraite: FactureExtraite) -> list[ResultatChamp]:
    obtenues = dict(extraite.valeurs().iter_valeurs())
    champs = dict(extraite.iter_champs())
    resultats: list[ResultatChamp] = []

    def ajouter(chemin: str, attendu: Any, obtenu: Any) -> None:
        if attendu is None:
            verdict: Verdict = "correct" if obtenu is None else "en_trop"
        elif obtenu is None:
            verdict = "manquant"
        else:
            verdict = "correct" if _egal(chemin, attendu, obtenu) else "faux"
        champ = champs.get(chemin)
        resultats.append(ResultatChamp(
            chemin, verdict, _texte(attendu), _texte(obtenu),
            champ.confiance if champ else None, champ.source.value if champ else None,
        ))

    for chemin, attendu in verite.attendus.items():
        ajouter(chemin, attendu, obtenues.get(chemin))

    # Taux de TVA lus qui n'existent pas sur la facture.
    if verite.taux is not None:
        cles_attendues = {chemin.split(".")[1] for chemin in verite.attendus if _LIGNE.match(chemin)}
        for chemin, obtenu in obtenues.items():
            m = _LIGNE.match(chemin)
            if m and m.group(1) not in cles_attendues and chemin.endswith(".taux"):
                ajouter(chemin, None, obtenu)
    return resultats
