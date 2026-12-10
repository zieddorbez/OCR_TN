"""Conversion des polygones du moteur (pixels) en coordonnées relatives, et
découpe d'une ligne de texte pour une seconde reconnaissance."""

from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np
from ocr_contracts.schemas import BBox

from ocr_worker.preprocessing.geometrie import ordonner_coins

_EPS = 1e-4


def _borne(v: float) -> float:
    return min(1.0, max(0.0, v))


def bbox_relative(
    page: int, x0: float, y0: float, x1: float, y1: float, largeur: int, hauteur: int
) -> BBox:
    rx0, ry0 = _borne(x0 / largeur), _borne(y0 / hauteur)
    rx1, ry1 = _borne(x1 / largeur), _borne(y1 / hauteur)
    # Une boîte d'un pixel collée au bord deviendrait vide après bornage.
    if rx1 - rx0 < _EPS:
        rx0, rx1 = max(0.0, rx1 - _EPS), min(1.0, rx0 + _EPS)
    if ry1 - ry0 < _EPS:
        ry0, ry1 = max(0.0, ry1 - _EPS), min(1.0, ry0 + _EPS)
    return BBox(page=page, x0=rx0, y0=ry0, x1=rx1, y1=ry1)


def polygone_vers_bbox(
    page: int, poly: Sequence[Sequence[float]] | np.ndarray, largeur: int, hauteur: int
) -> tuple[BBox, list[tuple[float, float]]]:
    pts = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    bbox = bbox_relative(
        page, pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max(), largeur, hauteur
    )
    rel = [(_borne(x / largeur), _borne(y / hauteur)) for x, y in pts[:4]]
    return bbox, rel


def decouper_ligne(image: np.ndarray, poly: Sequence[Sequence[float]] | np.ndarray) -> np.ndarray:
    """Découpe le quadrilatère d'une ligne et le remet à plat (même principe
    que PaddleOCR). Une ligne verticale est tournée pour être horizontale."""
    pts = ordonner_coins(np.asarray(poly, dtype=np.float32))
    largeur = int(max(np.linalg.norm(pts[0] - pts[1]), np.linalg.norm(pts[2] - pts[3])))
    hauteur = int(max(np.linalg.norm(pts[0] - pts[3]), np.linalg.norm(pts[1] - pts[2])))
    largeur, hauteur = max(largeur, 2), max(hauteur, 2)
    dst = np.array([[0, 0], [largeur, 0], [largeur, hauteur], [0, hauteur]], dtype=np.float32)
    mat = cv2.getPerspectiveTransform(pts, dst)
    crop = cv2.warpPerspective(
        image, mat, (largeur, hauteur), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC
    )
    if hauteur / largeur >= 1.5:
        crop = np.rot90(crop)
    return np.ascontiguousarray(crop)
