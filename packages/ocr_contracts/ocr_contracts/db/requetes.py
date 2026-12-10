"""Requêtes partagées, utilisables en sync (worker) comme en async (API) :
chaque fonction renvoie une instruction `select` à exécuter par l'appelant.

    lignes = session.execute(select_parametres_en_vigueur(d)).scalars().all()      # sync
    lignes = (await session.execute(select_parametres_en_vigueur(d))).scalars().all()  # async
    ctx_fiscal = contexte_fiscal(lignes)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date

from sqlalchemy import Select, or_, select

from ocr_contracts.db.models import FournisseurModele, OcrDocument, ParametreFiscal
from ocr_contracts.enums import CodeParametreFiscal, StatutDocument
from ocr_contracts.validation import ContexteFiscal


def select_parametres_en_vigueur(a_la_date: date) -> Select[tuple[ParametreFiscal]]:
    return select(ParametreFiscal).where(
        ParametreFiscal.date_debut <= a_la_date,
        or_(ParametreFiscal.date_fin.is_(None), ParametreFiscal.date_fin > a_la_date),
    )


def contexte_fiscal(parametres: Iterable[ParametreFiscal]) -> ContexteFiscal:
    taux, timbre, fodec = set(), None, None
    for p in parametres:
        if p.code is CodeParametreFiscal.TVA_TAUX:
            taux.add(p.valeur.normalize())
        elif p.code is CodeParametreFiscal.TIMBRE_FISCAL:
            timbre = p.valeur
        elif p.code is CodeParametreFiscal.FODEC_TAUX:
            fodec = p.valeur.normalize()
    if not taux:
        # Table vide ou date hors période : on retombe sur les valeurs par défaut
        # plutôt que de déclarer tous les taux « inconnus ».
        return ContexteFiscal()
    return ContexteFiscal(taux_tva=frozenset(taux), timbre=timbre, fodec_taux=fodec)


def select_doublon(
    societe_id: uuid.UUID,
    fournisseur_matricule: str,
    numero_facture: str,
    sauf_document: uuid.UUID,
) -> Select[tuple[uuid.UUID]]:
    return (
        select(OcrDocument.id)
        .where(
            OcrDocument.societe_id == societe_id,
            OcrDocument.fournisseur_matricule == fournisseur_matricule,
            OcrDocument.numero_facture == numero_facture,
            OcrDocument.id != sauf_document,
            OcrDocument.statut != StatutDocument.ERREUR,
        )
        .limit(1)
    )


def select_modeles_fournisseur(
    societe_id: uuid.UUID, matricule: str
) -> Select[tuple[FournisseurModele]]:
    return select(FournisseurModele).where(
        FournisseurModele.societe_id == societe_id,
        FournisseurModele.matricule_fiscal == matricule,
        FournisseurModele.actif.is_(True),
    )
