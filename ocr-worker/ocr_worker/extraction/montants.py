"""Montants : récapitulatif TVA, candidats par libellé et réconciliation.

Réconciliation : pour chaque total on garde les 3 meilleurs candidats (plus
« absent » pour FODEC, timbre et total TVA), puis on cherche la combinaison
qui vérifie HT + FODEC + TVA + timbre (+ droit de consommation) = TTC. Elle
départage les candidats (ex. « Total HT » en-tête de colonne vs total réel)
SANS augmenter leur confiance : un montant mal lu reste signalé.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from ocr_contracts.enums import Ecriture
from ocr_contracts.money import TOLERANCE_EQUILIBRE, ZERO_DT, arrondir_dt

from ocr_worker.extraction.document import Bloc, Candidat, DocumentIndex, meilleurs
from ocr_worker.extraction.normalize import MontantLu, trouver_montants, trouver_taux

CENT = Decimal(100)
TOLERANCE_LIGNE = Decimal("0.010")
ECART_MAX_CELLULE = 0.4  # fraction de largeur de page entre deux cellules d'une ligne
DECOTE_SANS_DECIMALES = 0.6  # « 50 » : plus probablement une quantité qu'un montant
SCORE_TVA_PAIRE = 0.95  # base × taux = montant : très sûr
SCORE_TVA_SEUL = 0.92  # « TVA 19 % ...... 172,710 »

CHAMPS_TOTAUX = ("total_ht", "fodec", "total_tva", "droit_consommation", "timbre_fiscal", "total_ttc")
FACULTATIFS = frozenset({"fodec", "total_tva", "droit_consommation", "timbre_fiscal"})


def lire_montants(texte: str) -> list[tuple[Decimal, str]]:
    return [(m.valeur, m.texte) for m in trouver_montants(texte) if m.valeur >= 0]


def _candidats_montant(index: DocumentIndex, cle: str) -> list[Candidat[Decimal]]:
    cands: list[Candidat[Decimal]] = []
    for bloc in index.avec_libelle(cle):
        if cle == "total_tva" and trouver_taux(bloc.texte):
            continue  # « TVA 19 % » : ligne du récapitulatif, pas le total
        for c in index.valeurs_pres_de(bloc, lire_montants):
            score = c.score
            if c.texte_brut and not any(s in c.texte_brut for s in ".,"):
                score *= DECOTE_SANS_DECIMALES
            # Les totaux sont en bas : légère préférence pour le bas de page.
            if c.bbox is not None:
                score *= 0.97 + 0.03 * c.bbox.y0
            cands.append(Candidat(c.valeur, score, c.bbox, c.texte_brut, c.origine))
    return cands


def candidats_totaux(index: DocumentIndex) -> dict[str, list[Candidat[Decimal]]]:
    return {cle: meilleurs(_candidats_montant(index, cle), 3) for cle in CHAMPS_TOTAUX} | {
        "retenue_source": meilleurs(_candidats_montant(index, "retenue_source"), 3),
        "net_a_payer": meilleurs(_candidats_montant(index, "net_a_payer"), 3),
    }


# --- récapitulatif TVA ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LigneTVALue:
    taux: Candidat[Decimal]
    base_ht: Candidat[Decimal] | None
    montant_tva: Candidat[Decimal] | None


def _tva_attendue(base: Decimal, taux: Decimal, fodec_taux: Decimal) -> tuple[Decimal, Decimal]:
    sans = arrondir_dt(base * taux / CENT)
    avec = arrondir_dt(base * (1 + fodec_taux / CENT) * taux / CENT)
    return sans, avec


def _segment(index: DocumentIndex, bloc: Bloc) -> list[Bloc]:
    """Blocs de la ligne qui appartiennent à la même « cellule » de tableau :
    le bloc du taux, ses voisins dans le sens de lecture (à droite en latin,
    à gauche en arabe) tant que l'écart reste < 0,4 de page, et un libellé
    « TVA » juste avant lui."""
    ligne = index.meme_ligne(bloc)
    i = ligne.index(bloc)
    arabe = bloc.ecriture is Ecriture.ARABE
    suivants = ligne[:i][::-1] if arabe else ligne[i + 1 :]
    precedent = (ligne[i + 1] if i + 1 < len(ligne) else None) if arabe else (ligne[i - 1] if i else None)
    segment = [bloc]
    for voisin in suivants:
        dernier = segment[-1]
        ecart = dernier.bbox.x0 - voisin.bbox.x1 if arabe else voisin.bbox.x0 - dernier.bbox.x1
        if ecart > ECART_MAX_CELLULE or trouver_taux(voisin.texte):
            break
        if voisin.libelles and not set(voisin.libelles) <= {"total_tva", "total_ht"}:
            break
        segment.append(voisin)
    if precedent is not None and "total_tva" in precedent.libelles and not trouver_montants(precedent.texte):
        segment.insert(0, precedent)
    return segment


_EXCLUS_TVA = frozenset({"fodec", "timbre_fiscal", "retenue_source", "total_ttc", "droit_consommation"})


def extraire_lignes_tva(
    index: DocumentIndex, taux_connus: frozenset[Decimal], fodec_taux: Decimal
) -> list[LigneTVALue]:
    """Lignes « taux + montants » du récapitulatif TVA.

    Une ligne est retenue si :
    - elle porte un taux en vigueur (19, 13, 7, 0…) ;
    - ET soit deux montants (base, TVA) cohérents (base × t ou base × 1,01 × t),
      soit un seul montant avec un libellé « TVA » sur la ligne,
      soit, sans montant sur la ligne, un seul montant juste sous le libellé
      « TVA t % » (tableau de totaux en colonnes).
    Les lignes d'articles (« Classeurs (TVA 7 %) 20 5,000 100,000 ») ont plus
    de deux montants sans paire cohérente : écartées. FODEC (1 %) et retenue
    (1,5 %) sont exclues par leur libellé.
    """
    par_taux: dict[Decimal, LigneTVALue] = {}
    scores: dict[Decimal, float] = {}
    vus: set[int] = set()
    for bloc in index.blocs:
        taux_bloc = [t for t in trouver_taux(bloc.texte) if t in taux_connus]
        if not taux_bloc or bloc.index in vus:
            continue
        segment = _segment(index, bloc)
        vus.update(b.index for b in segment)
        if any(set(b.libelles) & _EXCLUS_TVA for b in segment):
            continue
        taux = taux_bloc[0]
        a_libelle_tva = any("total_tva" in b.libelles for b in segment)
        montants: list[tuple[MontantLu, Bloc]] = [
            (m, b) for b in segment for m in trouver_montants(b.texte) if m.valeur >= 0
        ]
        montants = [(m, b) for m, b in montants if m.a_decimales] or montants
        conf = min(b.confiance for b in segment)
        cand_taux = Candidat(taux, conf, bloc.bbox, bloc.texte, "tva")

        ligne: LigneTVALue | None = None
        score = 0.0
        for (mb, bb), (mt, bt) in itertools.permutations(montants, 2):
            if mb.valeur <= mt.valeur and taux > 0 or mb.valeur == 0:
                continue
            sans, avec = _tva_attendue(mb.valeur, taux, fodec_taux)
            if abs(mt.valeur - sans) <= TOLERANCE_LIGNE or abs(mt.valeur - avec) <= TOLERANCE_LIGNE:
                s = SCORE_TVA_PAIRE * conf
                ligne = LigneTVALue(
                    cand_taux,
                    Candidat(mb.valeur, SCORE_TVA_PAIRE * bb.confiance, bb.bbox, mb.texte, "tva"),
                    Candidat(mt.valeur, SCORE_TVA_PAIRE * bt.confiance, bt.bbox, mt.texte, "tva"),
                )
                score = s
                break
        if ligne is None and not montants and a_libelle_tva:
            # Totaux en colonnes (« TOTAL TVA 19% » au-dessus de « 2 598,614 ») :
            # montant lu juste en dessous du libellé.
            dessous = [
                c for c in index.valeurs_pres_de(bloc, lire_montants, max_droite=0)
                if c.origine == "dessous"
            ]
            if len(dessous) == 1:
                c = dessous[0]
                score = c.score
                ligne = LigneTVALue(cand_taux, None, Candidat(c.valeur, score, c.bbox, c.texte_brut, "tva"))
        if ligne is None and len(montants) == 1 and a_libelle_tva:
            m, b = montants[0]
            score = SCORE_TVA_SEUL * conf
            ligne = LigneTVALue(
                cand_taux, None, Candidat(m.valeur, SCORE_TVA_SEUL * b.confiance, b.bbox, m.texte, "tva")
            )
        if ligne is None and len(montants) == 2 and a_libelle_tva and taux == 0:
            (m, b) = max(montants, key=lambda t: t[0].valeur)
            score = SCORE_TVA_SEUL * conf
            ligne = LigneTVALue(
                cand_taux, Candidat(m.valeur, score, b.bbox, m.texte, "tva"),
                Candidat(ZERO_DT, score, b.bbox, None, "tva"),
            )
        if ligne is not None and score > scores.get(taux, 0.0):
            par_taux[taux], scores[taux] = ligne, score
    return sorted(par_taux.values(), key=lambda lig: lig.taux.valeur, reverse=True)


# --- réconciliation ---------------------------------------------------------------


@dataclass(slots=True)
class Totaux:
    choisis: dict[str, Candidat[Decimal] | None]
    equilibre: bool


def reconcilier(
    cands: dict[str, list[Candidat[Decimal]]], lignes: Sequence[LigneTVALue]
) -> Totaux:
    somme_lignes = (
        sum((lig.montant_tva.valeur for lig in lignes if lig.montant_tva), ZERO_DT)
        if lignes and all(lig.montant_tva for lig in lignes)
        else None
    )
    options: list[list[Candidat[Decimal] | None]] = []
    for cle in CHAMPS_TOTAUX:
        opts: list[Candidat[Decimal] | None] = list(cands.get(cle, []))
        if cle in FACULTATIFS or not opts:
            opts.append(None)
        options.append(opts)

    meilleure: tuple[float, tuple[Candidat[Decimal] | None, ...]] | None = None
    for combo in itertools.product(*options):
        choix = dict(zip(CHAMPS_TOTAUX, combo, strict=True))
        ht, ttc = choix["total_ht"], choix["total_ttc"]
        if ht is None or ttc is None:
            continue
        tva = choix["total_tva"].valeur if choix["total_tva"] else somme_lignes
        if tva is None:
            continue
        if choix["total_tva"] and somme_lignes is not None and abs(tva - somme_lignes) > TOLERANCE_EQUILIBRE:
            continue
        calcule = ht.valeur + tva + sum(
            (choix[c].valeur for c in ("fodec", "droit_consommation", "timbre_fiscal") if choix[c]),
            ZERO_DT,
        )
        if abs(calcule - ttc.valeur) > TOLERANCE_EQUILIBRE:
            continue
        # Un même bloc ne peut pas servir deux champs.
        utilises = [(c.bbox, c.valeur) for c in combo if c is not None]
        if len(set(map(repr, utilises))) != len(utilises):
            continue
        score = sum(c.score for c in combo if c is not None)
        if meilleure is None or score > meilleure[0]:
            meilleure = (score, combo)

    if meilleure is not None:
        return Totaux(dict(zip(CHAMPS_TOTAUX, meilleure[1], strict=True)), equilibre=True)
    # Aucune combinaison équilibrée : meilleur candidat de chaque champ, la
    # validation signalera l'écart.
    return Totaux({cle: (cands.get(cle) or [None])[0] for cle in CHAMPS_TOTAUX}, equilibre=False)
