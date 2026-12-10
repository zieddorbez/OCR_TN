"""Mémoire fournisseur : lire les zones apprises et apprendre des corrections.

Une zone est mémorisée par chemin de champ (`total_ttc`, `lignes_tva.19.montant_tva`)
en coordonnées relatives, avec une ANCRE quand un libellé voisin existe
(« Total TTC »). À la lecture, on retrouve l'ancre et on décale la zone
d'autant : la position du bloc des totaux varie avec le nombre d'articles.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ocr_contracts.schemas import BBox, FactureValeurs
from ocr_contracts.schemas.fournisseur import ProfilFournisseur, ZoneModele, ZonesModele

from ocr_worker.extraction.document import Bloc, Candidat, DocumentIndex
from ocr_worker.extraction.identite import _lire_numero, _lire_rne, matricules_du_bloc
from ocr_worker.extraction.lexique import PAR_CLE
from ocr_worker.extraction.montants import lire_montants
from ocr_worker.extraction.normalize import corriger_confusions, trouver_dates, trouver_taux

SCORE_ZONE = 0.86
BONUS_PAR_CONFIRMATION = 0.02
BONUS_MAX = 0.10
SEUIL_IOU_MEME_ZONE = 0.4

# Chemin de champ -> clé du lexique de son libellé (ancre).
_LIBELLE_DU_CHAMP = {
    "total_ht": "total_ht", "fodec": "fodec", "total_tva": "total_tva",
    "droit_consommation": "droit_consommation", "timbre_fiscal": "timbre_fiscal",
    "total_ttc": "total_ttc", "retenue_source_montant": "retenue_source",
    "retenue_source_taux": "retenue_source", "net_a_payer": "net_a_payer",
    "numero_facture": "numero_facture", "date_facture": "date_facture",
    "date_echeance": "date_echeance", "fournisseur_matricule": "matricule",
    "client_matricule": "client", "fournisseur_rne": "rne",
}


@dataclass(frozen=True, slots=True)
class ModeleConnu:
    id: uuid.UUID
    empreinte: str
    zones: ZonesModele
    profil: ProfilFournisseur
    nb_utilisations: int = 0


def empreinte_mise_en_page(index: DocumentIndex) -> str:
    """Signature de la mise en page : ensemble des libellés lus (texte
    normalisé du libellé, pas des valeurs). Deux factures du même modèle de
    document ont la même ; un changement de logiciel de facturation la change."""
    libelles = set()
    for bloc in index.blocs:
        for cle in bloc.libelles:
            if m := PAR_CLE[cle].chercher(bloc.norm):
                libelles.add(f"{cle}:{m.group(0)}")
    return hashlib.sha256("|".join(sorted(libelles)).encode()).hexdigest()[:16]


def choisir_modele(modeles: Sequence[ModeleConnu], empreinte: str) -> ModeleConnu | None:
    if not modeles:
        return None
    for m in modeles:
        if m.empreinte == empreinte:
            return m
    return max(modeles, key=lambda m: m.nb_utilisations)


# --- lecture ------------------------------------------------------------------------


def _type_du_chemin(chemin: str) -> str:
    if chemin.endswith(".taux") or chemin == "retenue_source_taux":
        return "taux"
    if chemin in ("date_facture", "date_echeance"):
        return "date"
    if chemin in ("fournisseur_matricule", "client_matricule"):
        return "matricule"
    if chemin in ("numero_facture", "fournisseur_rne"):
        return chemin
    return "montant"


def _lecteur(chemin: str) -> Callable[[str], list[tuple[Any, str]]]:
    match _type_du_chemin(chemin):
        case "taux":
            return lambda t: [(x, t) for x in trouver_taux(t)]
        case "date":
            return lambda t: [(d.valeur, t) for d in trouver_dates(t)]
        case "matricule":
            return lambda t: matricules_du_bloc(corriger_confusions(t))
        case "numero_facture":
            return _lire_numero
        case "fournisseur_rne":
            return _lire_rne
        case _:
            return lire_montants


def _iou(a: BBox, b: BBox) -> float:
    if a.page != b.page:
        return 0.0
    ix = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
    iy = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
    inter = ix * iy
    union = a.largeur * a.hauteur + b.largeur * b.hauteur - inter
    return inter / union if union > 0 else 0.0


def _trouver_ancre(index: DocumentIndex, zone: ZoneModele) -> Bloc | None:
    if not zone.ancre_texte or zone.ancre_bbox is None:
        return None
    cible = zone.ancre_bbox
    possibles = [b for b in index.blocs if b.page == cible.page and zone.ancre_texte in b.norm]
    if not possibles:
        return None
    return min(possibles, key=lambda b: abs(b.bbox.y0 - cible.y0) + abs(b.bbox.x0 - cible.x0))


def _decaler(bbox: BBox, dx: float, dy: float) -> BBox | None:
    x0, y0, x1, y1 = bbox.x0 + dx, bbox.y0 + dy, bbox.x1 + dx, bbox.y1 + dy
    if x0 < 0 or y0 < 0 or x1 > 1 or y1 > 1:
        return None
    return BBox(page=bbox.page, x0=x0, y0=y0, x1=x1, y1=y1)


def lire_zones(index: DocumentIndex, modele: ModeleConnu) -> dict[str, Candidat[Any]]:
    """Lit chaque zone apprise ; renvoie chemin -> candidat (origine « modele »)."""
    resultats: dict[str, Candidat[Any]] = {}
    for chemin, zone in modele.zones.root.items():
        cible: BBox | None = zone.bbox
        if zone.ancre_texte:
            ancre = _trouver_ancre(index, zone)
            if ancre is None:
                continue  # mise en page différente : la zone n'est pas fiable ici
            assert zone.ancre_bbox is not None
            cible = _decaler(zone.bbox, ancre.bbox.x0 - zone.ancre_bbox.x0, ancre.bbox.y0 - zone.ancre_bbox.y0)
        if cible is None:
            continue
        marge_x = max(0.005, 0.15 * cible.largeur)
        marge_y = max(0.004, 0.3 * cible.hauteur)
        dedans = sorted(
            (
                b for b in index.blocs
                if b.page == cible.page
                and cible.x0 - marge_x <= b.bbox.centre[0] <= cible.x1 + marge_x
                and cible.y0 - marge_y <= b.bbox.centre[1] <= cible.y1 + marge_y
            ),
            key=lambda b: (b.ligne, b.bbox.x0),
        )
        if not dedans:
            continue
        texte = " ".join(b.texte for b in dedans)
        valeurs = _lecteur(chemin)(texte)
        if not valeurs:
            continue
        valeur, brut = valeurs[-1] if _type_du_chemin(chemin) == "montant" else valeurs[0]
        fiabilite = zone.nb_confirmations - 2 * zone.nb_echecs
        if fiabilite < 0:
            continue
        score = (SCORE_ZONE + min(BONUS_MAX, BONUS_PAR_CONFIRMATION * fiabilite)) * min(
            b.confiance for b in dedans
        )
        bbox = dedans[0].bbox
        for b in dedans[1:]:
            bbox = bbox.union(b.bbox)
        resultats[chemin] = Candidat(valeur, score, bbox, brut[:500], "modele")
    return resultats


# --- apprentissage --------------------------------------------------------------------


def _ancre_pour(index: DocumentIndex, chemin: str, bbox: BBox) -> tuple[str, BBox] | None:
    """Libellé le plus proche à gauche (même ligne) ou au-dessus de la zone."""
    cle = _LIBELLE_DU_CHAMP.get(chemin) or ("total_tva" if chemin.startswith("lignes_tva.") else None)
    if cle is None:
        return None
    meilleur: tuple[float, Bloc] | None = None
    for b in index.blocs:
        if b.page != bbox.page or cle not in b.libelles:
            continue
        cy = bbox.centre[1]
        meme_ligne = b.bbox.y0 - 0.01 <= cy <= b.bbox.y1 + 0.01
        dessus = 0 <= bbox.y0 - b.bbox.y1 <= 0.05 and b.bbox.x0 < bbox.x1 and bbox.x0 < b.bbox.x1
        if not (meme_ligne or dessus):
            continue
        distance = abs(bbox.x0 - b.bbox.x1) + abs(bbox.y0 - b.bbox.y0)
        if meilleur is None or distance < meilleur[0]:
            meilleur = (distance, b)
    if meilleur is None:
        return None
    bloc = meilleur[1]
    # Texte du libellé sans les nombres (« total ttc 1 190 780 » -> « total ttc ») :
    # plus discriminant que le seul motif du lexique.
    mots = [m for m in bloc.norm.split() if not any(c.isdigit() for c in m)]
    texte = " ".join(mots)
    if not texte:
        m = PAR_CLE[cle].chercher(bloc.norm)
        texte = m.group(0) if m else bloc.norm
    return texte[:120], bloc.bbox


def apprendre(
    zones: ZonesModele,
    zones_validees: dict[str, BBox],
    index: DocumentIndex,
) -> tuple[ZonesModele, int]:
    """Met à jour les zones avec celles validées par le comptable.

    Zone qui recouvre l'ancienne (IoU ≥ 0,4) : une confirmation de plus.
    Zone différente : on la remplace et on compte un échec de l'ancienne
    (si elle échoue plus qu'elle ne réussit, elle n'est plus lue).
    Renvoie (zones, nombre de zones corrigées).
    """
    nouvelles = dict(zones.root)
    corrigees = 0
    for chemin, bbox in zones_validees.items():
        ancre = _ancre_pour(index, chemin, bbox)
        ancienne = nouvelles.get(chemin)
        if ancienne is not None:
            # Compare dans le repère de l'ancre courante si elle a bougé.
            reference = ancienne.bbox
            if ancre and ancienne.ancre_bbox:
                decalee = _decaler(
                    ancienne.bbox,
                    ancre[1].x0 - ancienne.ancre_bbox.x0,
                    ancre[1].y0 - ancienne.ancre_bbox.y0,
                )
                reference = decalee or reference
            if _iou(reference, bbox) >= SEUIL_IOU_MEME_ZONE:
                nouvelles[chemin] = ZoneModele(
                    bbox=bbox,
                    ancre_texte=ancre[0] if ancre else None,
                    ancre_bbox=ancre[1] if ancre else None,
                    nb_confirmations=ancienne.nb_confirmations + 1,
                    nb_echecs=ancienne.nb_echecs,
                )
                continue
            corrigees += 1
        nouvelles[chemin] = ZoneModele(
            bbox=bbox,
            ancre_texte=ancre[0] if ancre else None,
            ancre_bbox=ancre[1] if ancre else None,
            nb_confirmations=1,
            nb_echecs=(ancienne.nb_echecs + 1) if ancienne else 0,
        )
    return ZonesModele(nouvelles), corrigees


def profil_depuis(valeurs: FactureValeurs, precedent: ProfilFournisseur | None) -> ProfilFournisseur:
    taux = sorted({lig.taux for lig in valeurs.lignes_tva}, reverse=True)
    if precedent:
        taux = sorted(set(taux) | set(precedent.taux_tva_habituels), reverse=True)
    return ProfilFournisseur(
        fodec_applicable=bool(valeurs.fodec and valeurs.fodec > 0),
        taux_tva_habituels=taux[:6],
        timbre_attendu=valeurs.timbre_fiscal is not None and valeurs.timbre_fiscal > 0,
        retenue_source_taux=valeurs.retenue_source_taux,
    )


__all__ = [
    "ModeleConnu", "apprendre", "choisir_modele", "empreinte_mise_en_page", "lire_zones",
    "profil_depuis",
]
