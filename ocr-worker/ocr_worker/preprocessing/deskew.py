"""Redressement de l'inclinaison (« deskew ») par profil de projection.

Principe : quand le texte est horizontal, la somme des pixels d'encre par
ligne alterne fortement (lignes de texte / interlignes). On cherche l'angle
qui maximise ce contraste : recherche grossière (pas de 0,5°) puis fine
(pas de 0,05°) sur une image réduite. Robuste aux tableaux, aux logos et aux
tampons, contrairement à minAreaRect sur tous les pixels.

Les rotations de 90/180/270° (photo prise de travers) sont traitées par le
classifieur d'orientation de PaddleOCR (voir ocr/engine.py), pas ici.
"""

from __future__ import annotations

import cv2
import numpy as np

_COTE_ANALYSE = 1400


def _binaire_reduit(gris: np.ndarray) -> np.ndarray:
    h, w = gris.shape[:2]
    echelle = min(1.0, _COTE_ANALYSE / max(h, w))
    petit = cv2.resize(gris, (round(w * echelle), round(h * echelle)), interpolation=cv2.INTER_AREA)
    _, binaire = cv2.threshold(petit, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    # Les grands aplats (logos, bandeaux noirs) faussent le profil : on les retire.
    _nb, labels, stats, _ = cv2.connectedComponentsWithStats(binaire, connectivity=8)
    aire_max = binaire.size * 0.01
    gros = np.where(stats[1:, cv2.CC_STAT_AREA] > aire_max)[0] + 1
    if len(gros):
        binaire[np.isin(labels, gros)] = 0
    return binaire


def _score(binaire: np.ndarray, angle: float) -> float:
    h, w = binaire.shape
    mat = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    tourne = cv2.warpAffine(binaire, mat, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    profil = tourne.sum(axis=1, dtype=np.float64)
    return float(np.square(np.diff(profil)).sum())


def estimer_inclinaison(gris: np.ndarray, angle_max: float = 15.0) -> float:
    """Angle (degrés, anti-horaire) à APPLIQUER pour remettre le texte à
    l'horizontale. 0.0 si la page n'a pas assez de texte pour décider."""
    binaire = _binaire_reduit(gris)
    if cv2.countNonZero(binaire) < binaire.size * 0.002:
        return 0.0

    def meilleur(angles: np.ndarray) -> float:
        scores = [_score(binaire, float(a)) for a in angles]
        return float(angles[int(np.argmax(scores))])

    grossier = meilleur(np.arange(-angle_max, angle_max + 1e-9, 0.5))
    fin = meilleur(np.arange(grossier - 0.5, grossier + 0.5 + 1e-9, 0.05))
    return round(fin, 2)
