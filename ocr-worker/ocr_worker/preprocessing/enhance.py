"""Amélioration photométrique de l'image d'OCR (niveaux de gris).

- Normalisation de l'éclairage : supprime ombres et dégradés des photos en
  divisant par une estimation du fond (texte retiré par fermeture morpho).
- CLAHE : contraste local adaptatif, borné pour ne pas amplifier le bruit.
- Débruitage léger (médian) pour les artefacts JPEG des photos.

Pas de binarisation : le détecteur de PaddleOCR travaille mieux en niveaux
de gris, et une binarisation ratée détruit des chiffres.
"""

from __future__ import annotations

import cv2
import numpy as np


def eclairage_irregulier(gris: np.ndarray) -> bool:
    """Vrai si le fond varie nettement (ombre, dégradé)."""
    petit = cv2.resize(gris, (64, 64), interpolation=cv2.INTER_AREA)
    fond = cv2.morphologyEx(petit, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    return float(np.percentile(fond, 95) - np.percentile(fond, 5)) > 25


def normaliser_eclairage(gris: np.ndarray, dpi: int) -> np.ndarray:
    # Taille du noyau > épaisseur des caractères (≈ 1 mm à 300 DPI = 12 px).
    k = max(15, int(dpi / 300 * 31)) | 1
    fond = cv2.morphologyEx(
        gris, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    )
    fond = cv2.medianBlur(fond, 21)
    return cv2.divide(gris, np.maximum(fond, 1), scale=255)


def contraste_faible(gris: np.ndarray) -> bool:
    """Vrai si l'encre est pâle (scan délavé, impression thermique fanée)."""
    encre = np.percentile(gris, 1)
    papier = np.percentile(gris, 90)
    return float(papier - encre) < 140


def etirer_contraste(gris: np.ndarray) -> np.ndarray:
    """Étire l'histogramme : encre (p1) -> 0, papier (p90) -> 255."""
    encre, papier = np.percentile(gris, 1), np.percentile(gris, 90)
    if papier - encre < 10:
        return gris
    lut = np.clip((np.arange(256) - encre) * 255.0 / (papier - encre), 0, 255).astype(np.uint8)
    return cv2.LUT(gris, lut)


def clahe(gris: np.ndarray, clip: float = 1.5) -> np.ndarray:
    return cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8)).apply(gris)


def debruiter(gris: np.ndarray) -> np.ndarray:
    return cv2.medianBlur(gris, 3)
