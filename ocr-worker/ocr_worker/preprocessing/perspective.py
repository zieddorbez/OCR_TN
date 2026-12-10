"""Détection et mise à plat de la feuille sur une PHOTO (perspective).

Conservateur : on ne corrige que si un quadrilatère convexe net, couvrant une
part importante de l'image, est trouvé. Sinon (photo déjà recadrée par
l'utilisateur dans l'app Capacitor, fond trop clair…) l'image est conservée.
"""

from __future__ import annotations

import cv2
import numpy as np

from ocr_worker.preprocessing.geometrie import redresser_quadrilatere

_COTE_ANALYSE = 1000
_AIRE_MIN = 0.25  # la feuille doit couvrir au moins 25 % de la photo
_AIRE_MAX = 0.97  # au-delà : déjà recadrée


def _candidats(gris: np.ndarray) -> list[np.ndarray]:
    flou = cv2.GaussianBlur(gris, (5, 5), 0)
    contours_bords = cv2.dilate(cv2.Canny(flou, 40, 120), np.ones((5, 5), np.uint8))
    _, clair = cv2.threshold(flou, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    clair = cv2.morphologyEx(clair, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    resultats = []
    for masque in (contours_bords, clair):
        contours, _ = cv2.findContours(masque, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        resultats.extend(sorted(contours, key=cv2.contourArea, reverse=True)[:3])
    return resultats


def detecter_feuille(image: np.ndarray) -> np.ndarray | None:
    """Coins de la feuille (4×2, pixels de l'image d'origine) ou None."""
    h, w = image.shape[:2]
    echelle = min(1.0, _COTE_ANALYSE / max(h, w))
    petit = cv2.resize(
        image, (round(w * echelle), round(h * echelle)), interpolation=cv2.INTER_AREA
    )
    gris = cv2.cvtColor(petit, cv2.COLOR_BGR2GRAY) if petit.ndim == 3 else petit
    aire_image = gris.shape[0] * gris.shape[1]

    for contour in _candidats(gris):
        perimetre = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * perimetre, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        ratio = cv2.contourArea(approx) / aire_image
        if _AIRE_MIN <= ratio <= _AIRE_MAX:
            return approx.reshape(4, 2).astype(np.float32) / echelle
    return None


def corriger_perspective(image: np.ndarray) -> tuple[np.ndarray, bool]:
    quad = detecter_feuille(image)
    if quad is None:
        return image, False
    try:
        return redresser_quadrilatere(image, quad), True
    except ValueError:
        return image, False
