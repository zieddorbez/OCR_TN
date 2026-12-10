"""Tests sur un vrai PostgreSQL (ignorés si OCR_TEST_DATABASE_URL est absent).

    OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:test@localhost:55432/compta pytest

ATTENTION : la base est remise à zéro (downgrade base puis upgrade head).
"""

from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("OCR_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="OCR_TEST_DATABASE_URL non défini")

if URL:
    from alembic import command
    from sqlalchemy import create_engine, inspect, select, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session
    from sqlalchemy.orm.exc import StaleDataError

    from ocr_contracts.db import FournisseurModele, OcrDocument, OcrPage, ParametreFiscal
    from ocr_contracts.db.migrate import make_config
    from ocr_contracts.enums import CodeParametreFiscal, SourceTexte, StatutDocument
    from ocr_contracts.schemas import Anomalie, FactureValeurs, ZonesModele

    from .test_schemas import BB, facture_extraite


@pytest.fixture(scope="module")
def engine():
    cfg = make_config(URL)
    command.downgrade(cfg, "base")
    eng = create_engine(URL)
    assert "document" not in inspect(eng).get_table_names(schema="ocr")
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s
        s.rollback()


def nouveau_document(**kw) -> OcrDocument:
    valeurs = {
        "societe_id": uuid.uuid4(),
        "nom_fichier": "facture.pdf",
        "mime_type": "application/pdf",
        "taille_octets": 12345,
        "sha256": uuid.uuid4().hex * 2,
        "storage_key": "societes/x/documents/y/original.pdf",
    }
    valeurs.update(kw)
    return OcrDocument(**valeurs)


def test_aller_retour_jsonb_au_millime(session):
    doc = nouveau_document(
        statut=StatutDocument.A_VERIFIER,
        extraction=facture_extraite(),
        anomalies=[
            Anomalie(
                code="CONFIANCE_FAIBLE",
                severite="BLOQUANTE",
                champ="lignes_tva.19.montant_tva",
                message="0.70",
            )
        ],
        total_ttc=Decimal("1190.780"),
        fournisseur_matricule="1234567APM000",
    )
    doc.pages.append(
        OcrPage(
            numero=1,
            largeur_px=2480,
            hauteur_px=3508,
            dpi=300,
            source_texte=SourceTexte.OCR,
            image_key="k",
        )
    )
    session.add(doc)
    session.commit()
    session.expire_all()

    relu = session.get(OcrDocument, doc.id)
    assert relu.extraction == facture_extraite()
    assert relu.extraction.total_ttc.valeur == Decimal("1190.780")
    assert relu.anomalies[0].champ == "lignes_tva.19.montant_tva"
    assert relu.total_ttc == Decimal("1190.780")
    assert relu.pages[0].dpi == 300
    assert relu.version == 1

    # Stocké en chaîne dans le JSONB : aucune conversion en flottant.
    brut = session.execute(
        text(
            "SELECT extraction->'total_ttc'->>'valeur', jsonb_typeof(extraction->'total_ttc'->'valeur') FROM ocr.document WHERE id=:i"
        ),
        {"i": doc.id},
    ).one()
    assert brut == ("1190.780", "string")


def test_requete_gin_jsonb(session):
    doc = nouveau_document(extraction=facture_extraite())
    session.add(doc)
    session.commit()
    n = session.scalar(
        select(text("count(*)"))
        .select_from(OcrDocument)
        .where(text("""extraction @> '{"fournisseur_matricule": {"valeur": "1234567APM000"}}'"""))
    )
    assert n >= 1


def test_verrou_optimiste(engine):
    with Session(engine) as s:
        doc = nouveau_document()
        s.add(doc)
        s.commit()
        doc_id = doc.id
    with Session(engine) as s1, Session(engine) as s2:
        a, b = s1.get(OcrDocument, doc_id), s2.get(OcrDocument, doc_id)
        a.correction = FactureValeurs(numero_facture="A")
        s1.commit()
        assert a.version == 2
        b.correction = FactureValeurs(numero_facture="B")
        with pytest.raises(StaleDataError):
            s2.commit()


def test_doublon_meme_fichier_meme_societe(session):
    societe, sha = uuid.uuid4(), "a" * 64
    session.add(nouveau_document(societe_id=societe, sha256=sha))
    session.commit()
    session.add(nouveau_document(societe_id=societe, sha256=sha))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(nouveau_document(societe_id=uuid.uuid4(), sha256=sha))  # autre société : OK
    session.commit()


@pytest.mark.parametrize(
    "champs",
    [
        {"fournisseur_matricule": "1234567apm000"},  # minuscules : non canonique
        {"fournisseur_matricule": "1234567AXM000"},  # code TVA inconnu
        {"sha256": "XYZ"},
        {"taille_octets": 0},
        {"total_ttc": Decimal(-1)},
    ],
)
def test_contraintes_check(session, champs):
    session.add(nouveau_document(**champs))
    with pytest.raises(IntegrityError):
        session.commit()


def test_statut_invalide_refuse_en_base(session):
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO ocr.document (societe_id, statut, nom_fichier, mime_type, taille_octets, sha256, storage_key) "
                "VALUES (gen_random_uuid(), 'INCONNU', 'f', 'application/pdf', 1, repeat('b', 64), 'k')"
            )
        )


def test_suppression_en_cascade_des_pages(session):
    doc = nouveau_document()
    doc.pages.append(
        OcrPage(
            numero=1,
            largeur_px=1,
            hauteur_px=1,
            dpi=300,
            source_texte=SourceTexte.PDF_NATIF,
            image_key="k",
        )
    )
    session.add(doc)
    session.commit()
    doc_id = doc.id
    assert (
        session.scalar(text("SELECT count(*) FROM ocr.page WHERE document_id=:i"), {"i": doc_id})
        == 1
    )
    session.execute(text("DELETE FROM ocr.document WHERE id=:i"), {"i": doc_id})
    session.commit()
    assert (
        session.scalar(text("SELECT count(*) FROM ocr.page WHERE document_id=:i"), {"i": doc_id})
        == 0
    )


def test_modele_fournisseur(session):
    m = FournisseurModele(
        societe_id=uuid.uuid4(),
        matricule_fiscal="1234567APM000",
        empreinte="e" * 16,
        zones=ZonesModele.model_validate({"total_ttc": {"bbox": BB, "ancre_texte": "Total TTC"}}),
    )
    session.add(m)
    session.commit()
    session.expire_all()
    relu = session.get(FournisseurModele, m.id)
    assert relu.zones.root["total_ttc"].ancre_texte == "Total TTC"
    assert relu.profil.fodec_applicable is None  # défaut


def test_parametres_fiscaux_initiaux(session):
    taux = session.scalars(
        select(ParametreFiscal.valeur).where(ParametreFiscal.code == CodeParametreFiscal.TVA_TAUX)
    ).all()
    assert sorted(taux) == [Decimal(0), Decimal(7), Decimal(13), Decimal(19)]
    timbre = session.scalar(
        select(ParametreFiscal).where(ParametreFiscal.code == CodeParametreFiscal.TIMBRE_FISCAL)
    )
    assert timbre.valeur == Decimal("1.000") and timbre.a_confirmer


def test_aucune_derive_modeles_migrations(engine):
    command.check(make_config(URL))  # lève une exception en cas de dérive
