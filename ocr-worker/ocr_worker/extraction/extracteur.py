"""Assemblage : ResultatOCRBrut -> FactureExtraite (+ empreinte, modèle utilisé).

Ordre :
1. index des blocs, libellés FR/AR ;
2. identité (matricules, numéro, dates, RNE, raison sociale) ;
3. modèle fournisseur (zones apprises) si le matricule est connu ;
4. récapitulatif TVA, candidats des totaux, réconciliation par l'équation ;
5. repli LLM si un champ critique manque ou si rien ne s'équilibre ;
6. dérivations (total TVA = Σ lignes, source CALCUL).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from ocr_contracts.enums import SourceChamp, SourceTexte, TypeDocument
from ocr_contracts.identifiants import MatriculeInvalide, normaliser_matricule
from ocr_contracts.money import ZERO_DT, somme
from ocr_contracts.schemas import Champ, FactureExtraite, LigneTVAExtraite, ResultatOCRBrut
from ocr_contracts.schemas.facture import chemin_ligne_tva
from ocr_contracts.validation import ContexteFiscal

from ocr_worker.extraction.document import Candidat, DocumentIndex, meilleurs
from ocr_worker.extraction.identite import (
    extraire_dates,
    extraire_matricules,
    extraire_numero,
    extraire_raison_sociale,
    extraire_rne,
)
from ocr_worker.extraction.memoire import (
    ModeleConnu,
    choisir_modele,
    empreinte_mise_en_page,
    lire_zones,
)
from ocr_worker.extraction.montants import (
    CHAMPS_TOTAUX,
    LigneTVALue,
    candidats_totaux,
    extraire_lignes_tva,
    reconcilier,
)
from ocr_worker.extraction.normalize import (
    devise_etrangere,
    trouver_dates,
    trouver_montants,
    trouver_taux,
)

SCORE_LLM = 0.5
LecteurLLM = Callable[[DocumentIndex], dict[str, str]]


@dataclass(slots=True)
class ContexteExtraction:
    fiscal: ContexteFiscal = field(default_factory=ContexteFiscal)
    matricule_societe: str | None = None
    modeles: Sequence[ModeleConnu] | Callable[[str], Sequence[ModeleConnu]] = ()
    llm: LecteurLLM | None = None


@dataclass(slots=True)
class ResultatExtraction:
    facture: FactureExtraite
    empreinte: str
    modele_id: uuid.UUID | None
    devise_detectee: str | None
    equilibre: bool
    llm_utilise: bool
    diagnostic: dict[str, Any]


class _Sources:
    """Origine d'un candidat -> SourceChamp (PDF natif vs OCR selon la page)."""

    def __init__(self, resultat: ResultatOCRBrut) -> None:
        self._natif = {p.numero for p in resultat.pages if p.source is SourceTexte.PDF_NATIF}

    def __call__(self, c: Candidat[Any]) -> SourceChamp:
        if c.origine == "modele":
            return SourceChamp.MODELE_FOURNISSEUR
        if c.origine == "llm":
            return SourceChamp.LLM
        if c.origine == "calcul":
            return SourceChamp.CALCUL
        if c.bbox is not None and c.bbox.page in self._natif:
            return SourceChamp.PDF_NATIF
        return SourceChamp.OCR


def _champ(c: Candidat[Any] | None, source: _Sources) -> Champ[Any] | None:
    if c is None:
        return None
    return Champ(
        valeur=c.valeur,
        confiance=round(min(1.0, max(0.0, c.score)), 3),
        source=source(c),
        bbox=c.bbox,
        texte_brut=(c.texte_brut or None) and c.texte_brut[:500],
    )


def _meilleur(*cands: Candidat[Any] | None) -> Candidat[Any] | None:
    presents = [c for c in cands if c is not None]
    return max(presents, key=lambda c: c.score) if presents else None


# --- LLM ------------------------------------------------------------------------------


def _localiser(index: DocumentIndex, valeur: Any, brut: str) -> Any:
    """Bbox du bloc contenant la valeur proposée par le LLM (ou None)."""
    for b in index.blocs:
        if isinstance(valeur, Decimal):
            if any(m.valeur == valeur for m in trouver_montants(b.texte)):
                return b.bbox
        elif isinstance(valeur, date):
            if any(d.valeur == valeur for d in trouver_dates(b.texte)):
                return b.bbox
        elif brut and brut.casefold() in b.texte.casefold():
            return b.bbox
    return None


def _candidats_llm(index: DocumentIndex, brut: dict[str, str]) -> dict[str, Candidat[Any]]:
    res: dict[str, Candidat[Any]] = {}
    for cle, texte in brut.items():
        valeur: Any = None
        if cle.endswith(("matricule",)):
            try:
                valeur = normaliser_matricule(texte)
            except MatriculeInvalide:
                continue
        elif cle == "date_facture":
            dates = trouver_dates(texte)
            valeur = dates[0].valeur if dates else None
        elif cle in ("numero_facture", "fournisseur_raison_sociale"):
            valeur = texte[:64] if cle == "numero_facture" else texte[:255]
        else:
            montants = trouver_montants(texte)
            valeur = montants[0].valeur if len(montants) == 1 and montants[0].valeur >= 0 else None
        if valeur is None:
            continue
        bbox = _localiser(index, valeur, texte)
        if bbox is None and cle not in ("fournisseur_raison_sociale",):
            continue  # valeur introuvable dans le document : probablement inventée
        res[cle] = Candidat(valeur, SCORE_LLM, bbox, texte, "llm")
    return res


def _lignes_llm(llm: dict[str, Candidat[Any]]) -> list[LigneTVALue]:
    lignes = []
    for t in ("19", "13", "7", "0"):
        base, montant = llm.get(f"tva_{t}_base"), llm.get(f"tva_{t}_montant")
        if montant is None:
            continue
        taux = Candidat(Decimal(t), SCORE_LLM, montant.bbox, f"{t} %", "llm")
        lignes.append(LigneTVALue(taux, base, montant))
    return lignes


# --- extraction ---------------------------------------------------------------------------


def _type_document(index: DocumentIndex) -> Candidat[TypeDocument] | None:
    for b in index.blocs:
        if b.page == index.pages()[0] and b.bbox.y0 < 0.35 and "avoir" in b.libelles:
            return Candidat(TypeDocument.AVOIR, 0.9 * b.confiance, b.bbox, b.texte, "libelle")
    return None


_TAUX_RS = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)\s?%")


def extraire(resultat: ResultatOCRBrut, ctx: ContexteExtraction) -> ResultatExtraction:
    index = DocumentIndex(resultat)
    source = _Sources(resultat)
    empreinte = empreinte_mise_en_page(index)
    diag: dict[str, Any] = {"blocs": len(index.blocs)}

    # 1. identité
    fournisseur, client = extraire_matricules(index, ctx.matricule_societe)
    numero = extraire_numero(index)
    date_facture, echeance = extraire_dates(index)
    rne = extraire_rne(index)
    raison = extraire_raison_sociale(index, fournisseur)

    # 2. modèle fournisseur
    zones: dict[str, Candidat[Any]] = {}
    modele: ModeleConnu | None = None
    if fournisseur is not None:
        modeles = ctx.modeles(fournisseur.valeur) if callable(ctx.modeles) else ctx.modeles
        modele = choisir_modele(list(modeles), empreinte)
        if modele is not None:
            zones = lire_zones(index, modele)
            diag["zones_lues"] = sorted(zones)

    numero = _meilleur(numero, zones.get("numero_facture"))
    date_facture = _meilleur(date_facture, zones.get("date_facture"))
    echeance = _meilleur(echeance, zones.get("date_echeance"))
    client = _meilleur(client, zones.get("client_matricule"))
    rne = _meilleur(rne, zones.get("fournisseur_rne"))

    # 3. montants
    fodec_taux = ctx.fiscal.fodec_taux or ZERO_DT
    lignes = extraire_lignes_tva(index, ctx.fiscal.taux_tva, fodec_taux)
    lignes = _fusionner_lignes_modele(lignes, zones)
    cands = candidats_totaux(index)
    for cle in CHAMPS_TOTAUX:
        if cle in zones:
            cands[cle] = meilleurs([*cands[cle], zones[cle]], 4)
    totaux = reconcilier(cands, lignes)

    # 4. repli LLM
    critiques_absents = [
        nom for nom, c in (
            ("fournisseur_matricule", fournisseur), ("numero_facture", numero),
            ("date_facture", date_facture), ("total_ht", totaux.choisis["total_ht"]),
            ("total_ttc", totaux.choisis["total_ttc"]),
        ) if c is None
    ]
    llm_utilise = False
    if ctx.llm is not None and (critiques_absents or not totaux.equilibre):
        llm = _candidats_llm(index, ctx.llm(index))
        llm_utilise = bool(llm)
        diag["llm_champs"] = sorted(llm)
        fournisseur = fournisseur or llm.get("fournisseur_matricule")
        client = client or llm.get("client_matricule")
        numero = numero or llm.get("numero_facture")
        date_facture = date_facture or llm.get("date_facture")
        raison = raison or llm.get("fournisseur_raison_sociale")
        if not totaux.equilibre:
            for cle in CHAMPS_TOTAUX:
                if cle in llm:
                    cands[cle] = [*cands.get(cle, []), llm[cle]]
            lignes_essai = lignes or _lignes_llm(llm)
            essai = reconcilier(cands, lignes_essai)
            if essai.equilibre:
                totaux, lignes = essai, lignes_essai

    choisis = totaux.choisis
    # 5. total TVA déduit des lignes
    total_tva = choisis["total_tva"]
    if total_tva is None and lignes and all(lig.montant_tva for lig in lignes):
        montants = [lig.montant_tva for lig in lignes if lig.montant_tva]
        total_tva = Candidat(
            somme([m.valeur for m in montants]), min(m.score for m in montants), None,
            None, "calcul",
        )

    # 6. retenue à la source et net à payer (hors équation TTC)
    rs_montant = _meilleur(*cands["retenue_source"][:1], zones.get("retenue_source_montant"))
    rs_taux: Candidat[Decimal] | None = None
    for b in index.avec_libelle("retenue_source"):
        taux = [t for t in trouver_taux(b.texte) if t > 0]
        if taux:
            rs_taux = Candidat(taux[0], 0.9 * b.confiance, b.bbox, b.texte, "libelle")
            break
    if rs_montant is not None and rs_taux is not None and rs_montant.valeur == rs_taux.valeur:
        rs_montant = None  # « RS 1,5 % » lu comme montant
    net = _meilleur(*cands["net_a_payer"][:1], zones.get("net_a_payer"))
    ttc = choisis["total_ttc"]
    if net is not None and ttc is not None and rs_montant is None and net.valeur == ttc.valeur:
        net = None  # « Net à payer » = TTC : rien de plus à stocker

    devise = devise_etrangere(index.texte_complet())
    facture = FactureExtraite(
        type_document=_champ(_type_document(index), source),
        fournisseur_raison_sociale=_champ(raison, source),
        fournisseur_matricule=_champ(fournisseur, source),
        fournisseur_rne=_champ(rne, source),
        client_matricule=_champ(client, source),
        numero_facture=_champ(numero, source),
        date_facture=_champ(date_facture, source),
        date_echeance=_champ(echeance, source),
        lignes_tva=[
            LigneTVAExtraite(
                taux=_champ(lig.taux, source),
                base_ht=_champ(lig.base_ht, source),
                montant_tva=_champ(lig.montant_tva, source),
            )
            for lig in lignes
        ],
        total_ht=_champ(choisis["total_ht"], source),
        fodec=_champ(choisis["fodec"], source),
        total_tva=_champ(total_tva, source),
        droit_consommation=_champ(choisis["droit_consommation"], source),
        timbre_fiscal=_champ(choisis["timbre_fiscal"], source),
        total_ttc=_champ(choisis["total_ttc"], source),
        retenue_source_taux=_champ(rs_taux, source),
        retenue_source_montant=_champ(rs_montant, source),
        net_a_payer=_champ(net, source),
    )
    diag["equilibre"] = totaux.equilibre
    return ResultatExtraction(
        facture=facture,
        empreinte=empreinte,
        modele_id=modele.id if modele and zones else None,
        devise_detectee=devise,
        equilibre=totaux.equilibre,
        llm_utilise=llm_utilise,
        diagnostic=diag,
    )


def _fusionner_lignes_modele(
    lignes: list[LigneTVALue], zones: dict[str, Candidat[Any]]
) -> list[LigneTVALue]:
    """Complète / remplace les lignes TVA par celles lues dans les zones apprises."""
    par_taux = {lig.taux.valeur: lig for lig in lignes}
    taux_zones = {
        Decimal(chemin.split(".")[1]) for chemin in zones if chemin.startswith("lignes_tva.")
    }
    for taux in taux_zones:
        montant = zones.get(chemin_ligne_tva(taux, "montant_tva"))
        if montant is None:
            continue
        base = zones.get(chemin_ligne_tva(taux, "base_ht"))
        existante = par_taux.get(taux)
        if existante and existante.montant_tva and existante.montant_tva.score >= montant.score:
            continue
        cand_taux = Candidat(taux, montant.score, montant.bbox, None, "modele")
        par_taux[taux] = LigneTVALue(cand_taux, base or (existante.base_ht if existante else None), montant)
    return sorted(par_taux.values(), key=lambda lig: lig.taux.valeur, reverse=True)
