"""Enchaînement du pré-traitement d'une page.

Deux images en sortie, de MÊME géométrie (mêmes coordonnées relatives) :
- `image_affichage` : couleur, redressée (le comptable voit le cachet) ;
- `image_ocr` : niveaux de gris améliorés, envoyée à PaddleOCR.

Les PDF natifs ne sont pas retouchés : leur texte vient de la couche PDF.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from ocr_worker.preprocessing import enhance
from ocr_worker.preprocessing.deskew import estimer_inclinaison
from ocr_worker.preprocessing.geometrie import pivoter
from ocr_worker.preprocessing.perspective import corriger_perspective
from ocr_worker.preprocessing.source import MotNatif, Origine, PageSource
from ocr_worker.preprocessing.stamps import attenuer_tampons

SEUIL_ANGLE = 0.15  # degrés : en dessous, on ne pivote pas (perte de netteté inutile)


@dataclass(slots=True)
class PagePretraitee:
    numero: int
    origine: Origine
    dpi: int
    image_affichage: np.ndarray  # BGR
    image_ocr: np.ndarray  # BGR (gris répliqué), attendu par PaddleOCR
    angle_redressement: float = 0.0
    operations: list[str] = field(default_factory=list)
    mots_natifs: list[MotNatif] = field(default_factory=list)
    duree_ms: int = 0

    @property
    def largeur(self) -> int:
        return int(self.image_affichage.shape[1])

    @property
    def hauteur(self) -> int:
        return int(self.image_affichage.shape[0])

    def appliquer_rotation_quart(self, angle: int) -> None:
        """Rotation 90/180/270 décidée par le classifieur d'orientation."""
        from ocr_worker.preprocessing.geometrie import pivoter_quart

        if angle % 360:
            self.image_affichage = pivoter_quart(self.image_affichage, angle)
            self.image_ocr = pivoter_quart(self.image_ocr, angle)
            self.angle_redressement = round(self.angle_redressement + angle, 2)
            self.operations.append(f"orientation:{angle}")


def pretraiter(page: PageSource) -> PagePretraitee:
    debut = time.perf_counter()
    image = page.image
    ops: list[str] = []

    if page.origine is Origine.PDF_NATIF:
        return PagePretraitee(
            numero=page.numero,
            origine=page.origine,
            dpi=page.dpi,
            image_affichage=image,
            image_ocr=image,
            mots_natifs=page.mots_natifs,
            duree_ms=int((time.perf_counter() - debut) * 1000),
        )

    if page.origine is Origine.PHOTO:
        image, corrige = corriger_perspective(image)
        if corrige:
            ops.append("perspective")

    angle = estimer_inclinaison(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    if abs(angle) >= SEUIL_ANGLE:
        image = pivoter(image, angle)
        ops.append(f"deskew:{angle:+.2f}")
    else:
        angle = 0.0

    gris, rapport = attenuer_tampons(image, page.dpi)
    if rapport.applique:
        ops.append(f"tampons:{len(rapport.regions)}")

    if page.origine is Origine.PHOTO or enhance.eclairage_irregulier(gris):
        # Le fond devient uniforme : un CLAHE ensuite ne ferait qu'amplifier
        # le bruit (artefacts JPEG visibles en hachures).
        gris = enhance.normaliser_eclairage(gris, page.dpi)
        ops.append("eclairage")
    elif enhance.contraste_faible(gris):
        gris = enhance.clahe(enhance.etirer_contraste(gris))
        ops.append("contraste+clahe")
    if page.origine is Origine.PHOTO:
        gris = enhance.debruiter(gris)
        ops.append("median3")

    return PagePretraitee(
        numero=page.numero,
        origine=page.origine,
        dpi=page.dpi,
        image_affichage=image,
        image_ocr=cv2.cvtColor(gris, cv2.COLOR_GRAY2BGR),
        angle_redressement=angle,
        operations=ops,
        duree_ms=int((time.perf_counter() - debut) * 1000),
    )
