"""Mise en ordre de lecture et regroupement en lignes.

Les blocs sont rangés de haut en bas, puis de gauche à droite dans une
ligne. Deux blocs sont sur la même ligne si leurs bandes verticales se
recouvrent d'au moins la moitié de la plus petite hauteur. C'est la base de
la logique spatiale de l'étape 4 (« libellé -> valeur à droite »).
"""

from __future__ import annotations

from ocr_contracts.schemas import BlocOCR


def _recouvrement_vertical(a: BlocOCR, b: BlocOCR) -> float:
    haut = max(a.bbox.y0, b.bbox.y0)
    bas = min(a.bbox.y1, b.bbox.y1)
    hauteur_min = min(a.bbox.hauteur, b.bbox.hauteur)
    return max(0.0, bas - haut) / hauteur_min if hauteur_min > 0 else 0.0


def ordonner_en_lignes(blocs: list[BlocOCR]) -> list[BlocOCR]:
    lignes: list[list[BlocOCR]] = []
    for bloc in sorted(blocs, key=lambda b: (b.bbox.page, b.bbox.centre[1])):
        cible = None
        for ligne in reversed(lignes[-3:]):  # seules les dernières lignes peuvent recouvrir
            if ligne[0].bbox.page == bloc.bbox.page and any(
                _recouvrement_vertical(bloc, autre) >= 0.5 for autre in ligne
            ):
                cible = ligne
                break
        if cible is None:
            lignes.append([bloc])
        else:
            cible.append(bloc)

    resultat: list[BlocOCR] = []
    for index, ligne in enumerate(lignes):
        for bloc in sorted(ligne, key=lambda b: b.bbox.x0):
            resultat.append(bloc.model_copy(update={"ligne": index}))
    return resultat
