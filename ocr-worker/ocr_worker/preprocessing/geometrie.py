"""Transformations géométriques. Elles s'appliquent à l'image d'AFFICHAGE et à
l'image d'OCR, pour que les boîtes relatives soient valables sur les deux."""

from __future__ import annotations

import cv2
import numpy as np

BLANC = (255, 255, 255)


def pivoter(image: np.ndarray, angle_deg: float) -> np.ndarray:
    """Rotation (sens anti-horaire si angle > 0) avec agrandissement du canevas
    et fond blanc : aucun bord de la facture n'est coupé."""
    if abs(angle_deg) < 1e-6:
        return image
    h, w = image.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2, h / 2), angle_deg, 1.0)
    cos, sin = abs(mat[0, 0]), abs(mat[0, 1])
    nw, nh = round(h * sin + w * cos), round(h * cos + w * sin)
    mat[0, 2] += (nw - w) / 2
    mat[1, 2] += (nh - h) / 2
    valeur_bord = BLANC if image.ndim == 3 else 255
    return cv2.warpAffine(image, mat, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=valeur_bord)


def pivoter_quart(image: np.ndarray, angle_deg: int) -> np.ndarray:
    """Rotation exacte de 90/180/270° (anti-horaire), sans interpolation."""
    codes = {
        90: cv2.ROTATE_90_COUNTERCLOCKWISE,
        180: cv2.ROTATE_180,
        270: cv2.ROTATE_90_CLOCKWISE,
    }
    angle = angle_deg % 360
    if angle == 0:
        return image
    if angle not in codes:
        raise ValueError(f"angle non multiple de 90° : {angle_deg}")
    return cv2.rotate(image, codes[angle])


def ordonner_coins(pts: np.ndarray) -> np.ndarray:
    """4 points -> (haut-gauche, haut-droit, bas-droit, bas-gauche)."""
    pts = pts.reshape(4, 2).astype(np.float32)
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


RATIO_A4 = 2**0.5  # hauteur / largeur d'une feuille A4 (portrait)


def _ajuster_format(largeur: int, hauteur: int, tolerance: float = 0.12) -> tuple[int, int]:
    """La perspective raccourcit les bords : les proportions mesurées sont
    approximatives. Si elles sont proches de l'A4 (portrait ou paysage), on
    adopte les proportions exactes de l'A4, format de l'immense majorité des
    factures."""
    ratio = hauteur / largeur
    for cible in (RATIO_A4, 1 / RATIO_A4):
        if abs(ratio / cible - 1) <= tolerance:
            return round(hauteur / cible), hauteur
    return largeur, hauteur


def redresser_quadrilatere(image: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """Remet à plat le quadrilatère (perspective) en rectangle."""
    tl, tr, br, bl = ordonner_coins(quad)
    largeur = round(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    hauteur = round(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    largeur, hauteur = _ajuster_format(largeur, hauteur)
    if largeur < 10 or hauteur < 10:
        raise ValueError("quadrilatère dégénéré")
    dst = np.array(
        [[0, 0], [largeur - 1, 0], [largeur - 1, hauteur - 1], [0, hauteur - 1]],
        dtype=np.float32,
    )
    mat = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl]), dst)
    return cv2.warpPerspective(
        image, mat, (largeur, hauteur), flags=cv2.INTER_CUBIC, borderValue=BLANC
    )
