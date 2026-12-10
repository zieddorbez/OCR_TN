"""Traitement complet sur un vrai PostgreSQL (ignoré si OCR_TEST_DATABASE_URL
est absent). Le PDF natif évite Paddle : on teste la tâche, la base, le
stockage et l'apprentissage, pas l'OCR.

    OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:test@localhost:55432/compta pytest

ATTENTION : la base est remise à zéro (downgrade base puis upgrade head).
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

URL = os.environ.get("OCR_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="OCR_TEST_DATABASE_URL non défini")

if URL:
    from alembic import command
    from ocr_contracts.db import FournisseurModele, OcrDocument
    from ocr_contracts.db.migrate import make_config
    from ocr_contracts.enums import CodeAnomalie, SourceChamp, StatutDocument
    from ocr_contracts.schemas import BBox
    from ocr_contracts.storage_keys import original_key, page_image_key
    from ocr_contracts.tasks import ApprendreCorrectionPayload, ProcessDocumentPayload
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from ocr_worker.config import Settings
    from ocr_worker.storage import LocalStorage
    from ocr_worker.traitement import Dependances, apprendre_correction, traiter

from synthetique import facture_pdf

SOCIETE_MF = "7654321BAM000"
MAINTENANT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def sessions():
    cfg = make_config(URL)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    yield sessionmaker(eng, expire_on_commit=False)
    eng.dispose()


@pytest.fixture
def deps(sessions, tmp_path):
    settings = Settings(storage_backend="local", local_storage_root=tmp_path, precharger_modeles=False)
    return Dependances(settings=settings, storage=LocalStorage(settings), sessions=sessions,
                       maintenant=lambda: MAINTENANT)


def deposer(deps, data: bytes | None = None, statut=None, societe=None):
    data = data or facture_pdf()
    societe = societe or uuid.uuid4()
    doc_id = uuid.uuid4()
    cle = original_key(societe, doc_id, "pdf")
    deps.storage.put_bytes(cle, data, "application/pdf")
    with deps.sessions.begin() as s:
        s.add(OcrDocument(
            id=doc_id, societe_id=societe, statut=statut or StatutDocument.EN_FILE,
            nom_fichier="facture.pdf", mime_type="application/pdf", taille_octets=len(data),
            sha256=hashlib.sha256(data + doc_id.bytes).hexdigest(), storage_key=cle,
        ))
    return ProcessDocumentPayload(
        document_id=doc_id, societe_id=societe, storage_key=cle, mime_type="application/pdf",
        societe_matricule=SOCIETE_MF,
    )


def charger(deps, doc_id):
    with deps.sessions() as s:
        doc = s.get(OcrDocument, doc_id)
        doc.pages  # noqa: B018 (chargement)
        return doc


def test_pdf_natif_valide_auto(deps):
    p = deposer(deps)
    resume = traiter(p, deps)
    assert resume["statut"] == "VALIDE_AUTO" and resume["anomalies"] == [] and resume["equilibre"]

    doc = charger(deps, p.document_id)
    assert doc.statut is StatutDocument.VALIDE_AUTO
    assert doc.tentatives == 1 and doc.traitement_fin == MAINTENANT
    assert doc.fournisseur_matricule == "1234567APM000"
    assert doc.numero_facture == "FA-2026/0042"
    assert doc.total_ttc == Decimal("1190.780")
    assert doc.extraction.total_ttc.source is SourceChamp.PDF_NATIF
    assert doc.raw_ocr.pages[0].blocs and doc.confiance_min >= Decimal("0.85")
    assert [pg.numero for pg in doc.pages] == [1]
    assert doc.pages[0].image_key == page_image_key(p.societe_id, p.document_id, 1)
    assert deps.storage.get_bytes(doc.pages[0].image_key)[:3] == b"\xff\xd8\xff"  # JPEG


def test_idempotent_et_retraitement(deps):
    p = deposer(deps)
    traiter(p, deps)
    # Re-livraison du même message : rien ne change.
    assert traiter(p, deps) == {"document_id": str(p.document_id), "ignore": True}
    assert charger(deps, p.document_id).tentatives == 1
    # Relance volontaire (l'API repasse le document EN_FILE) : pages remplacées.
    with deps.sessions.begin() as s:
        s.get(OcrDocument, p.document_id).statut = StatutDocument.EN_FILE
    traiter(p, deps)
    doc = charger(deps, p.document_id)
    assert doc.tentatives == 2 and len(doc.pages) == 1


def test_doublon_detecte(deps):
    p1 = deposer(deps)
    traiter(p1, deps)
    p2 = deposer(deps, societe=p1.societe_id)
    resume = traiter(p2, deps)
    assert resume["statut"] == "A_VERIFIER"
    assert CodeAnomalie.DOUBLON_POSSIBLE.value in resume["anomalies"]


def test_reprise_apres_crash_en_cours(deps):
    p = deposer(deps, statut=StatutDocument.EN_COURS)
    assert traiter(p, deps)["statut"] == "VALIDE_AUTO"


def test_mauvaise_societe_introuvable(deps):
    from ocr_worker.traitement import DocumentIntrouvable

    p = deposer(deps)
    autre = p.model_copy(update={"societe_id": uuid.uuid4()})
    with pytest.raises(DocumentIntrouvable):
        traiter(autre, deps)


def test_apprentissage_puis_utilisation_du_modele(deps):
    p = deposer(deps)
    traiter(p, deps)
    # Validation par le comptable (étape 5 : l'API passe VALIDE et envoie les zones).
    with deps.sessions.begin() as s:
        doc = s.get(OcrDocument, p.document_id)
        doc.statut = StatutDocument.VALIDE
        zones = {chemin: c.bbox for chemin, c in doc.extraction.iter_champs() if c.bbox}
    resume = apprendre_correction(
        ApprendreCorrectionPayload(document_id=p.document_id, societe_id=p.societe_id, zones=zones), deps
    )
    assert resume["appris"] and resume["corrigees"] == 0
    # Deuxième validation identique : confirmations, pas de nouveau modèle.
    apprendre_correction(
        ApprendreCorrectionPayload(document_id=p.document_id, societe_id=p.societe_id, zones=zones), deps
    )
    with deps.sessions() as s:
        (modele,) = s.execute(
            select(FournisseurModele).where(FournisseurModele.societe_id == p.societe_id)
        ).scalars().all()
        assert modele.matricule_fiscal == "1234567APM000"
        assert modele.zones.root["total_ttc"].nb_confirmations == 2
        assert modele.profil.fodec_applicable and modele.profil.timbre_attendu
        assert modele.libelle == "SOCIETE EXEMPLE DE FOURNITURES SARL"

    # Facture suivante du même fournisseur : le modèle est lu et compté.
    p2 = deposer(deps, societe=p.societe_id)
    resume2 = traiter(p2, deps)
    assert resume2["modele"] == str(modele.id)
    with deps.sessions() as s:
        assert s.get(FournisseurModele, modele.id).nb_utilisations == 1
        assert s.get(OcrDocument, p2.document_id).modele_id == modele.id


def test_apprentissage_refuse_si_non_valide(deps):
    p = deposer(deps)
    traiter(p, deps)
    resume = apprendre_correction(
        ApprendreCorrectionPayload(document_id=p.document_id, societe_id=p.societe_id,
                                   zones={"total_ttc": BBox(page=1, x0=0.1, y0=0.1, x1=0.2, y1=0.2)}),
        deps,
    )
    assert resume == {"appris": False, "raison": "statut VALIDE_AUTO"}


# --- tâche Celery (exécution locale, sans broker) -------------------------------------


@pytest.fixture
def tache(deps, monkeypatch):
    from ocr_worker import tasks

    monkeypatch.setattr(tasks, "_deps", lambda: deps)
    return tasks.process_document


def test_tache_fichier_illisible_en_erreur_sans_retry(deps, tache):
    p = deposer(deps, data=b"%PDF-1.7 pas vraiment un pdf")
    res = tache.apply(args=[p.model_dump(mode="json")]).get()
    assert res["statut"] == "ERREUR"
    doc = charger(deps, p.document_id)
    assert doc.statut is StatutDocument.ERREUR and doc.erreur.startswith("Document illisible")
    assert doc.tentatives == 1


def test_tache_erreur_transitoire_retry_puis_erreur(deps, tache, monkeypatch):
    p = deposer(deps)
    appels = []

    def panne(cle):
        appels.append(cle)
        raise ConnectionError("stockage injoignable")

    monkeypatch.setattr(deps.storage, "get_bytes", panne)
    res = tache.apply(args=[p.model_dump(mode="json")])
    assert res.get()["statut"] == "ERREUR"
    assert len(appels) == 4  # 1 + 3 retries
    doc = charger(deps, p.document_id)
    assert doc.statut is StatutDocument.ERREUR and doc.tentatives == 4
    assert "temporaire" in doc.erreur


def test_tache_succes(deps, tache):
    p = deposer(deps)
    assert tache.apply(args=[p.model_dump(mode="json")]).get()["statut"] == "VALIDE_AUTO"
