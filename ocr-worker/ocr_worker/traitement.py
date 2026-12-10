"""Traitement d'un document, hors Celery (testable avec une vraie base).

Trois transactions COURTES, jamais de verrou pendant l'OCR (30 s et plus) :

1. réserver : verrou de ligne, EN_FILE|EN_COURS -> EN_COURS, tentatives + 1 ;
2. (sans transaction) lire le fichier, OCR, images de pages, extraction ;
   lectures ponctuelles : modèles fournisseur, paramètres fiscaux, doublon ;
3. enregistrer : verrou de ligne, vérifie que le document est toujours
   EN_COURS (pas supprimé / relancé entre-temps), écrit tout, statut final.

Idempotent : une re-livraison (worker tué, `acks_late`) repart de l'étape 1 ;
un document déjà traité (VALIDE_AUTO, A_VERIFIER, VALIDE…) est ignoré.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from ocr_contracts.db.models import FournisseurModele, OcrDocument, OcrPage
from ocr_contracts.db.requetes import (
    contexte_fiscal,
    select_doublon,
    select_modeles_fournisseur,
    select_parametres_en_vigueur,
)
from ocr_contracts.enums import StatutDocument, transition_autorisee
from ocr_contracts.schemas import FactureValeurs
from ocr_contracts.schemas.fournisseur import ProfilFournisseur, ZonesModele
from ocr_contracts.storage_keys import page_image_key
from ocr_contracts.tasks import PIPELINE_VERSION, ApprendreCorrectionPayload, ProcessDocumentPayload
from ocr_contracts.validation import ContexteValidation, valider_extraction
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from ocr_worker.config import Settings
from ocr_worker.db import transaction
from ocr_worker.extraction import ContexteExtraction, extraire
from ocr_worker.extraction.document import DocumentIndex
from ocr_worker.extraction.llm import ClientOllama
from ocr_worker.extraction.memoire import (
    ModeleConnu,
    apprendre,
    empreinte_mise_en_page,
    profil_depuis,
)
from ocr_worker.lecture import lire_document
from ocr_worker.storage import ObjectStorage

log = logging.getLogger(__name__)

STATUTS_A_TRAITER = frozenset({StatutDocument.EN_FILE, StatutDocument.EN_COURS})
MAX_ERREUR = 1000


class DocumentIntrouvable(Exception):
    pass


@dataclass(slots=True)
class Dependances:
    settings: Settings
    storage: ObjectStorage
    sessions: sessionmaker[Session]
    moteur: Any = None  # MoteurOCR (None : singleton du processus, chargé à la demande)
    llm_transport: Any = None  # httpx transport (tests)
    maintenant: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


def _verrouiller(session: Session, document_id: uuid.UUID, societe_id: uuid.UUID) -> OcrDocument:
    doc = session.execute(
        select(OcrDocument)
        .where(OcrDocument.id == document_id, OcrDocument.societe_id == societe_id)
        .with_for_update()
    ).scalar_one_or_none()
    if doc is None:
        raise DocumentIntrouvable(str(document_id))
    return doc


# --- 1. réserver -----------------------------------------------------------------------


def reserver(p: ProcessDocumentPayload, deps: Dependances) -> bool:
    """True si le document doit être traité par cet appel."""
    with transaction(deps.sessions) as s:
        doc = _verrouiller(s, p.document_id, p.societe_id)
        if doc.statut not in STATUTS_A_TRAITER:
            log.info("document déjà traité, tâche ignorée", extra={"statut": doc.statut.value})
            return False
        doc.statut = StatutDocument.EN_COURS
        doc.tentatives += 1
        doc.traitement_debut = deps.maintenant()
        doc.traitement_fin = None
        doc.erreur = None
        return True


def marquer_erreur(p: ProcessDocumentPayload, deps: Dependances, message: str) -> None:
    with transaction(deps.sessions) as s:
        try:
            doc = _verrouiller(s, p.document_id, p.societe_id)
        except DocumentIntrouvable:
            return
        if doc.statut is not StatutDocument.EN_COURS:
            return
        doc.statut = StatutDocument.ERREUR
        doc.erreur = message[:MAX_ERREUR]
        doc.traitement_fin = deps.maintenant()


# --- 2. calcul -----------------------------------------------------------------------------


def _modeles(deps: Dependances, societe_id: uuid.UUID) -> Callable[[str], list[ModeleConnu]]:
    def charger(matricule: str) -> list[ModeleConnu]:
        with deps.sessions() as s:
            rows = s.execute(select_modeles_fournisseur(societe_id, matricule)).scalars().all()
            return [
                ModeleConnu(m.id, m.empreinte, m.zones, m.profil, m.nb_utilisations) for m in rows
            ]

    return charger


def _contexte_fiscal_au(deps: Dependances, jour: date):  # type: ignore[no-untyped-def]
    with deps.sessions() as s:
        return contexte_fiscal(s.execute(select_parametres_en_vigueur(jour)).scalars().all())


def traiter(p: ProcessDocumentPayload, deps: Dependances) -> dict[str, Any]:
    if p.pipeline_version > PIPELINE_VERSION:
        raise ValueError(f"pipeline v{p.pipeline_version} inconnu de ce worker (v{PIPELINE_VERSION})")
    if not reserver(p, deps):
        return {"document_id": str(p.document_id), "ignore": True}

    settings = deps.settings
    data = deps.storage.get_bytes(p.storage_key)
    lecture = lire_document(data, p.mime_type, settings, moteur=deps.moteur)

    # Images de pages AVANT l'écriture en base : une page référencée existe toujours.
    for page in lecture.pages:
        deps.storage.put_bytes(
            page_image_key(p.societe_id, p.document_id, page.numero), page.jpeg, "image/jpeg"
        )

    aujourd_hui = deps.maintenant().date()
    llm = None
    if settings.llm_enabled and p.use_llm:
        llm = ClientOllama(
            settings.ollama_base_url, settings.ollama_model, settings.ollama_timeout_s,
            transport=deps.llm_transport,
        )
    try:
        extraction = extraire(
            lecture.resultat,
            ContexteExtraction(
                fiscal=_contexte_fiscal_au(deps, aujourd_hui),
                matricule_societe=p.societe_matricule,
                modeles=_modeles(deps, p.societe_id),
                llm=llm,
            ),
        )
    finally:
        if llm is not None:
            llm.close()
    facture = extraction.facture

    valeurs = facture.valeurs()
    doublon = None
    if valeurs.fournisseur_matricule and valeurs.numero_facture:
        with deps.sessions() as s:
            doublon = s.execute(
                select_doublon(
                    p.societe_id, valeurs.fournisseur_matricule, valeurs.numero_facture, p.document_id
                )
            ).scalar_one_or_none()
    ctx = ContexteValidation(
        fiscal=_contexte_fiscal_au(deps, valeurs.date_facture or aujourd_hui),
        matricule_societe=p.societe_matricule,
        doublon_de=doublon,
        devise_detectee=extraction.devise_detectee,
        aujourd_hui=aujourd_hui,
    )
    validation = valider_extraction(facture, ctx)
    statut = StatutDocument(validation.statut)

    # --- 3. enregistrer -------------------------------------------------------------
    with transaction(deps.sessions) as s:
        doc = _verrouiller(s, p.document_id, p.societe_id)
        if doc.statut is not StatutDocument.EN_COURS or not transition_autorisee(doc.statut, statut):
            log.warning("document modifié pendant le traitement : résultat abandonné",
                        extra={"statut": doc.statut.value})
            return {"document_id": str(p.document_id), "ignore": True}
        doc.raw_ocr = lecture.resultat
        doc.extraction = facture
        doc.anomalies = validation.anomalies
        doc.confiance_min = (
            Decimal(str(round(validation.confiance_min, 3)))
            if validation.confiance_min is not None else None
        )
        doc.statut = statut
        doc.pipeline_version = PIPELINE_VERSION
        doc.nb_pages = len(lecture.pages)
        doc.fournisseur_matricule = valeurs.fournisseur_matricule
        doc.numero_facture = valeurs.numero_facture
        doc.date_facture = valeurs.date_facture
        doc.total_ttc = valeurs.total_ttc
        doc.modele_id = extraction.modele_id
        doc.traitement_fin = deps.maintenant()
        doc.erreur = None
        # Retraitement : supprimer les anciennes pages AVANT d'insérer les
        # nouvelles (l'unité de travail ferait les INSERT d'abord -> doublon
        # sur (document_id, numero)).
        doc.pages.clear()
        s.flush()
        doc.pages = [
            OcrPage(
                numero=pg.numero, largeur_px=pg.largeur_px, hauteur_px=pg.hauteur_px, dpi=pg.dpi,
                angle_redressement=Decimal(str(round(pg.angle_redressement, 2))),
                source_texte=pg.source_texte,
                image_key=page_image_key(p.societe_id, p.document_id, pg.numero),
            )
            for pg in lecture.pages
        ]
        if extraction.modele_id is not None:
            modele = s.get(FournisseurModele, extraction.modele_id, with_for_update=True)
            if modele is not None:
                modele.nb_utilisations += 1
                modele.dernier_usage_le = deps.maintenant()

    resume = {
        "document_id": str(p.document_id),
        "statut": statut.value,
        "pages": len(lecture.pages),
        "anomalies": [a.code.value for a in validation.anomalies],
        "confiance_min": validation.confiance_min,
        "equilibre": extraction.equilibre,
        "modele": str(extraction.modele_id) if extraction.modele_id else None,
        "llm": extraction.llm_utilise,
        "duree_ocr_ms": lecture.resultat.duree_ms,
    }
    log.info("document traité", extra=resume)
    return resume


# --- apprentissage -------------------------------------------------------------------------


def apprendre_correction(p: ApprendreCorrectionPayload, deps: Dependances) -> dict[str, Any]:
    """Mémorise les zones validées par le comptable pour ce fournisseur et
    cette mise en page (empreinte). Upsert concurrent-safe : INSERT … ON
    CONFLICT DO NOTHING puis verrou de ligne."""
    with transaction(deps.sessions) as s:
        doc = s.execute(
            select(OcrDocument).where(
                OcrDocument.id == p.document_id, OcrDocument.societe_id == p.societe_id
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentIntrouvable(str(p.document_id))
        if doc.statut is not StatutDocument.VALIDE or doc.raw_ocr is None:
            return {"appris": False, "raison": f"statut {doc.statut.value}"}
        valeurs: FactureValeurs | None = doc.correction or (
            doc.extraction.valeurs() if doc.extraction else None
        )
        if valeurs is None or valeurs.fournisseur_matricule is None:
            return {"appris": False, "raison": "matricule fournisseur inconnu"}

        index = DocumentIndex(doc.raw_ocr)
        empreinte = empreinte_mise_en_page(index)
        matricule = valeurs.fournisseur_matricule
        s.execute(
            insert(FournisseurModele)
            .values(
                societe_id=p.societe_id, matricule_fiscal=matricule, empreinte=empreinte,
                libelle=valeurs.fournisseur_raison_sociale,
                zones=ZonesModele(), profil=ProfilFournisseur(),
            )
            .on_conflict_do_nothing()
        )
        modele = s.execute(
            select(FournisseurModele)
            .where(
                FournisseurModele.societe_id == p.societe_id,
                FournisseurModele.matricule_fiscal == matricule,
                FournisseurModele.empreinte == empreinte,
            )
            .with_for_update()
        ).scalar_one()
        zones, corrigees = apprendre(modele.zones, dict(p.zones), index)
        modele.zones = zones  # réaffectation : SQLAlchemy ne voit pas les mutations JSONB
        modele.profil = profil_depuis(valeurs, modele.profil)
        modele.nb_corrections += corrigees
        modele.libelle = valeurs.fournisseur_raison_sociale or modele.libelle
        modele.actif = True
        resume = {
            "appris": True, "modele_id": str(modele.id), "zones": len(zones.root),
            "corrigees": corrigees, "empreinte": empreinte,
        }
    log.info("mémoire fournisseur mise à jour", extra=resume)
    return resume
