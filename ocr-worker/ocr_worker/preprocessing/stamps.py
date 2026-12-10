"""Atténuation des cachets humides bleus / violets / rouges.

Difficulté : un cachet chevauche souvent les montants, et une facture peut
contenir du texte imprimé en couleur (raison sociale en bleu…) qu'il faut
garder lisible.

Méthode :
1. Pixels « encre de couleur » : saturés et pas trop sombres (HSV).
2. On regroupe ces pixels en régions et on ne garde que celles qui ont une
   forme de cachet (taille, proportions, densité). Une ligne de texte
   imprimée en bleu est longue et fine : elle est écartée.
3. Dans ces régions seulement, le niveau de gris devient la VALEUR HSV
   (canal le plus lumineux) : une encre de couleur y paraît claire, alors
   qu'une encre noire reste sombre dans tous les canaux. Les pixels de pure
   encre de couleur sont ramenés au niveau du papier.

Résultat : le texte noir sous le cachet est conservé, le cachet disparaît
presque. On renvoie une image en niveaux de gris.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

_S_MIN, _V_MIN = 60, 50
# Teintes OpenCV (0..180) : rouge (deux bouts), bleu, violet.
_TEINTES = ((0, 12), (158, 180), (90, 157))


@dataclass(slots=True)
class RapportTampons:
    regions: list[tuple[int, int, int, int]] = field(default_factory=list)  # x, y, w, h
    fraction_couleur: float = 0.0

    @property
    def applique(self) -> bool:
        return bool(self.regions)


def masque_encre_couleur(bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    sature = (s >= _S_MIN) & (v >= _V_MIN)
    teinte = np.zeros_like(sature)
    for bas, haut in _TEINTES:
        teinte |= (h >= bas) & (h <= haut)
    return ((sature & teinte) * 255).astype(np.uint8)


def _regions_cachets(masque: np.ndarray, dpi: int) -> list[tuple[int, int, int, int]]:
    aire_page = masque.shape[0] * masque.shape[1]
    noyau = max(3, int(dpi / 300 * 25)) | 1
    fusion = cv2.morphologyEx(masque, cv2.MORPH_CLOSE, np.ones((noyau, noyau), np.uint8))
    nb, _, stats, _ = cv2.connectedComponentsWithStats(fusion, connectivity=8)
    regions = []
    for i in range(1, nb):
        x, y, w, h, _aire = stats[i]
        boite = w * h
        if not (0.0015 * aire_page <= boite <= 0.20 * aire_page):
            continue
        if not (0.25 <= w / h <= 4.0):
            continue
        densite = cv2.countNonZero(masque[y : y + h, x : x + w]) / boite
        if densite < 0.03:
            continue
        regions.append((int(x), int(y), int(w), int(h)))
    return regions


def attenuer_tampons(bgr: np.ndarray, dpi: int) -> tuple[np.ndarray, RapportTampons]:
    gris = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    masque = masque_encre_couleur(bgr)
    rapport = RapportTampons(fraction_couleur=cv2.countNonZero(masque) / masque.size)
    if rapport.fraction_couleur < 0.0005:
        return gris, rapport

    rapport.regions = _regions_cachets(masque, dpi)
    if not rapport.regions:
        return gris, rapport

    valeur = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[:, :, 2]
    marge = max(2, int(dpi / 300 * 8))
    h_img, w_img = gris.shape
    for x, y, w, h in rapport.regions:
        y0, y1 = max(0, y - marge), min(h_img, y + h + marge)
        x0, x1 = max(0, x - marge), min(w_img, x + w + marge)
        zone = gris[y0:y1, x0:x1]
        v_zone = valeur[y0:y1, x0:x1]
        zone[:] = v_zone
        # Niveau du papier mesuré LOCALEMENT (ombre de photo : il varie).
        papier = int(np.percentile(v_zone, 95))
        encre = masque[y0:y1, x0:x1] > 0
        # Halo d'anticrénelage / flou JPEG du cachet : dilatation de 2 px.
        encre = cv2.dilate(encre.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        # Encre noire = sombre dans TOUS les canaux (valeur HSV basse). La
        # luminance ne convient pas : un bleu foncé a une luminance basse.
        noir = valeur[y0:y1, x0:x1] < 90
        zone[encre & ~noir] = papier
    return gris, rapport
