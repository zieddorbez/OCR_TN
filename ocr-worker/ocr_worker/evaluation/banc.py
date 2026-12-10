"""Exécution du banc : lecture -> extraction -> validation, sans base ni file."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date

from ocr_contracts.validation import ContexteValidation, valider_extraction

from ocr_worker.config import Settings
from ocr_worker.evaluation.comparaison import ResultatChamp, comparer
from ocr_worker.evaluation.verite import Piece
from ocr_worker.extraction import ContexteExtraction, extraire
from ocr_worker.lecture import lire_document

# Seuils de confiance rejoués pour le calibrage (l'OCR n'est pas refait).
SEUILS = (0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95)


@dataclass(slots=True)
class ResultatPiece:
    fichier: str
    etiquettes: list[str]
    duree_s: float
    statut: str | None = None
    confiance_min: float | None = None
    anomalies: list[str] = field(default_factory=list)
    champs: list[ResultatChamp] = field(default_factory=list)
    statut_par_seuil: dict[float, str] = field(default_factory=dict)
    sources_texte: list[str] = field(default_factory=list)
    erreur: str | None = None

    @property
    def exacte(self) -> bool:
        return self.erreur is None and all(c.verdict == "correct" for c in self.champs)

    @property
    def critique_fausse(self) -> bool:
        return any(c.critique and c.verdict != "correct" for c in self.champs)

    def auto(self, seuil: float | None = None) -> bool:
        statut = self.statut if seuil is None else self.statut_par_seuil.get(seuil)
        return statut == "VALIDE_AUTO"

    def faux_auto(self, seuil: float | None = None) -> bool:
        """Validée automatiquement alors qu'un champ critique est faux : le pire cas."""
        return self.auto(seuil) and self.critique_fausse


def evaluer_piece(
    piece: Piece,
    settings: Settings,
    aujourd_hui: date,
    societe_matricule: str | None = None,
    seuil: float = 0.85,
) -> ResultatPiece:
    debut = time.perf_counter()
    r = ResultatPiece(str(piece.fichier), list(piece.verite.etiquettes), 0.0)
    matricule = piece.verite.societe_matricule or societe_matricule
    try:
        lecture = lire_document(piece.fichier.read_bytes(), piece.mime, settings)
        r.sources_texte = [p.source.value for p in lecture.resultat.pages]
        extraction = extraire(lecture.resultat, ContexteExtraction(matricule_societe=matricule))
        facture = extraction.facture

        def contexte(s: float) -> ContexteValidation:
            return ContexteValidation(
                matricule_societe=matricule,
                devise_detectee=extraction.devise_detectee,
                aujourd_hui=aujourd_hui,
                seuil_confiance=s,
            )

        validation = valider_extraction(facture, contexte(seuil))
        r.statut = str(validation.statut.value if hasattr(validation.statut, "value") else validation.statut)
        r.confiance_min = validation.confiance_min
        r.anomalies = [a.code.value for a in validation.anomalies]
        r.champs = comparer(piece.verite, facture)
        for s in SEUILS:
            v = valider_extraction(facture, contexte(s))
            r.statut_par_seuil[s] = str(v.statut.value if hasattr(v.statut, "value") else v.statut)
    except Exception as e:  # noqa: BLE001 - une pièce illisible ne doit pas arrêter le banc
        r.erreur = f"{type(e).__name__}: {e}"[:300]
    r.duree_s = round(time.perf_counter() - debut, 3)
    return r
