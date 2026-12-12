"""Moteur OCR bilingue français / arabe au-dessus de PaddleOCR 3.x.

Stratégie (une seule détection de texte par page) :
1. Orientation de la page (0/90/180/270°) par le classifieur PaddleOCR, pour
   les scans et photos. La rotation est appliquée par nous aux DEUX images
   (affichage + OCR) : les boîtes restent valables pour l'écran.
2. Pipeline PaddleOCR latin (`lang="fr"`, PP-OCRv6) : détection + orientation
   de ligne + reconnaissance. Tous les résultats sont conservés, même à score
   faible (seuil 0), car ils servent de candidats à l'étape 3.
3. Les lignes dont le score latin est faible (< OCR_SEUIL_ESSAI_ARABE) sont
   découpées et relues par le reconnaisseur ARABE seul (sans nouvelle
   détection). On garde la lecture arabe si elle est nettement meilleure et
   contient réellement de l'écriture arabe. PaddleOCR remet le texte arabe
   dans l'ordre de lecture.

Les montants et matricules étant en chiffres latins, la seconde passe ne
concerne en pratique que les mentions en arabe (raison sociale, adresse…).

Le code Paddle est isolé derrière `Backends` : la logique ci-dessous est
testée avec un faux backend, sans modèles.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from ocr_contracts.enums import Ecriture
from ocr_contracts.schemas import BlocOCR

from ocr_worker.config import Settings
from ocr_worker.ocr.geometrie import decouper_ligne, polygone_vers_bbox
from ocr_worker.ocr.layout import ordonner_en_lignes
from ocr_worker.ocr.texte import ecriture, proportion_arabe
from ocr_worker.preprocessing.pipeline import PagePretraitee
from ocr_worker.preprocessing.source import Origine
from ocr_worker.runtime import register_warmup

log = logging.getLogger(__name__)

MODELE_ORIENTATION = "PP-LCNet_x1_0_doc_ori"
MODELE_REC_ARABE = "arabic_PP-OCRv5_mobile_rec"
SEUIL_ORIENTATION = 0.85
MARGE_ARABE = 0.05


@dataclass(frozen=True, slots=True)
class LigneBrute:
    polygone: np.ndarray  # 4×2, pixels de l'image d'OCR
    texte: str
    score: float
    retournee: bool = False  # ligne lue à 180° par le classifieur de ligne


class Backends(Protocol):
    def orientation(self, image: np.ndarray) -> tuple[int, float]: ...
    def lire_latin(self, image: np.ndarray) -> list[LigneBrute]: ...
    def reconnaitre_arabe(self, lignes: list[np.ndarray]) -> list[tuple[str, float]]: ...
    def info(self) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# Implémentation PaddleOCR
# ---------------------------------------------------------------------------


class PaddleBackends:
    """Charge les modèles UNE fois par process (voir runtime.init_process)."""

    def __init__(self, settings: Settings) -> None:
        from paddleocr import DocImgOrientationClassification, PaddleOCR, TextRecognition

        self._latin = PaddleOCR(
            lang="fr",
            device="cpu",
            use_doc_orientation_classify=False,  # fait par nous, avant (voir module)
            use_doc_unwarping=False,
            use_textline_orientation=True,
            text_rec_score_thresh=0.0,
            text_det_limit_type="max",
            text_det_limit_side_len=settings.det_limit_side_len,
            cpu_threads=settings.cpu_threads,
            enable_mkldnn=settings.mkldnn,
        )
        self._orientation = DocImgOrientationClassification(
            model_name=MODELE_ORIENTATION, device="cpu", cpu_threads=settings.cpu_threads,
            enable_mkldnn=settings.mkldnn,
        )
        self._arabe = TextRecognition(
            model_name=MODELE_REC_ARABE, device="cpu", cpu_threads=settings.cpu_threads,
            enable_mkldnn=settings.mkldnn,
        )

    def orientation(self, image: np.ndarray) -> tuple[int, float]:
        res = next(iter(self._orientation.predict(image, batch_size=1)))
        return int(res["label_names"][0]), float(res["scores"][0])

    def lire_latin(self, image: np.ndarray) -> list[LigneBrute]:
        res = next(iter(self._latin.predict(image)))
        angles = list(res.get("textline_orientation_angles") or [])
        lignes = []
        for i, (poly, texte, score) in enumerate(
            zip(res["rec_polys"], res["rec_texts"], res["rec_scores"], strict=True)
        ):
            lignes.append(
                LigneBrute(
                    polygone=np.asarray(poly, dtype=np.float32),
                    texte=str(texte),
                    score=float(score),
                    retournee=i < len(angles) and angles[i] == 1,
                )
            )
        return lignes

    def reconnaitre_arabe(self, lignes: list[np.ndarray]) -> list[tuple[str, float]]:
        if not lignes:
            return []
        return [
            (str(r["rec_text"]), float(r["rec_score"]))
            for r in self._arabe.predict(lignes, batch_size=8)
        ]

    def info(self) -> dict[str, Any]:
        import paddleocr

        return {
            "paddleocr": paddleocr.__version__,
            "modeles": {
                "fr": "PP-OCRv6_medium_det + PP-OCRv6_medium_rec",
                "ar": MODELE_REC_ARABE,
                "orientation": MODELE_ORIENTATION,
            },
        }


# ---------------------------------------------------------------------------
# Logique bilingue
# ---------------------------------------------------------------------------


class MoteurOCR:
    def __init__(self, backends: Backends, settings: Settings) -> None:
        self._b = backends
        self._seuil_arabe = settings.seuil_essai_arabe

    def info(self) -> dict[str, Any]:
        return self._b.info()

    def orienter(self, page: PagePretraitee) -> int:
        """Corrige une page tournée de 90/180/270°. Renvoie l'angle appliqué."""
        if page.origine is Origine.PDF_NATIF:
            return 0
        angle, score = self._b.orientation(page.image_ocr)
        if angle % 360 and score >= SEUIL_ORIENTATION:
            page.appliquer_rotation_quart(angle)
            return angle
        return 0

    def lire(self, page: PagePretraitee) -> list[BlocOCR]:
        image = page.image_ocr
        hauteur, largeur = image.shape[:2]
        lignes = self._b.lire_latin(image)

        a_relire = [i for i, ligne in enumerate(lignes) if ligne.score < self._seuil_arabe]
        relectures: dict[int, tuple[str, float]] = {}
        if a_relire:
            decoupes = []
            for i in a_relire:
                crop = decouper_ligne(image, lignes[i].polygone)
                decoupes.append(np.rot90(crop, 2) if lignes[i].retournee else crop)
            relectures = dict(zip(a_relire, self._b.reconnaitre_arabe(decoupes), strict=True))

        blocs: list[BlocOCR] = []
        for i, ligne in enumerate(lignes):
            texte, score, ecrit = ligne.texte, ligne.score, ecriture(ligne.texte)
            if i in relectures:
                texte_ar, score_ar = relectures[i]
                if score_ar >= score + MARGE_ARABE and proportion_arabe(texte_ar) >= 0.3:
                    texte, score, ecrit = texte_ar, score_ar, Ecriture.ARABE
            if not texte.strip():
                continue
            bbox, poly = polygone_vers_bbox(page.numero, ligne.polygone, largeur, hauteur)
            blocs.append(
                BlocOCR(
                    texte=texte.strip(),
                    confiance=max(0.0, min(1.0, score)),
                    bbox=bbox,
                    polygone=poly,
                    ecriture=ecrit,
                )
            )
        log.debug(
            "page lue",
            extra={"page": page.numero, "lignes": len(blocs), "relues_arabe": len(relectures)},
        )
        return ordonner_en_lignes(blocs)


# ---------------------------------------------------------------------------
# Singleton par process
# ---------------------------------------------------------------------------

_moteur: MoteurOCR | None = None
_verrou = threading.Lock()


def obtenir_moteur(settings: Settings) -> MoteurOCR:
    global _moteur
    if _moteur is None:
        with _verrou:
            if _moteur is None:
                _moteur = MoteurOCR(PaddleBackends(settings), settings)
    return _moteur


@register_warmup
def _prechargement(settings: Settings) -> None:
    """Charge les modèles au démarrage du process worker (et non à la
    première facture), pour que la sonde « prêt » soit honnête."""
    if settings.precharger_modeles:
        obtenir_moteur(settings)
