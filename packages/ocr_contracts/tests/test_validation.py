from datetime import date
from decimal import Decimal

import pytest

from ocr_contracts.enums import CodeAnomalie as C
from ocr_contracts.enums import Severite
from ocr_contracts.enums import StatutDocument as S
from ocr_contracts.schemas import FactureValeurs
from ocr_contracts.validation import (
    ContexteFiscal,
    ContexteValidation,
    valider,
    valider_correction,
    valider_extraction,
)

from .test_schemas import facture_extraite

CTX = ContexteValidation(aujourd_hui=date(2026, 12, 10), matricule_societe="7654321BAM000")


def facture(**modifs) -> FactureValeurs:
    base = {
        "fournisseur_matricule": "1234567APM000",
        "client_matricule": "7654321BAM000",
        "numero_facture": "FA-2026/0042",
        "date_facture": "2026-11-30",
        "lignes_tva": [
            {"taux": "19", "base_ht": "900.000", "montant_tva": "172.710"},
            {"taux": "7", "base_ht": "100.000", "montant_tva": "7.070"},
        ],
        "total_ht": "1000.000",
        "fodec": "10.000",
        "total_tva": "179.780",
        "timbre_fiscal": "1.000",
        "total_ttc": "1190.780",
    }
    base.update(modifs)
    return FactureValeurs.model_validate(base)


def codes(resultat):
    return {a.code for a in resultat.anomalies}


def test_facture_equilibree_valide_auto():
    r = valider_correction(facture(), CTX)
    assert r.anomalies == [] and r.statut is S.VALIDE_AUTO and r.ecart_ttc == Decimal(0)


@pytest.mark.parametrize(("ttc", "attendu"), [("1190.785", S.VALIDE_AUTO), ("1190.786", S.A_VERIFIER), ("1190.774", S.A_VERIFIER)])
def test_tolerance_equilibre_0_005(ttc, attendu):
    r = valider(facture(total_ttc=ttc), CTX)
    assert r.statut is attendu


def test_ecart_signale_avec_valeurs():
    r = valider(facture(total_ttc="1191.780"), CTX)
    eq = next(a for a in r.anomalies if a.code is C.EQUILIBRE_TTC)
    assert eq.attendu == "1190.780" and eq.lu == "1191.780" and r.ecart_ttc == Decimal("-1.000")


def test_tva_sans_fodec_acceptee():
    v = facture(fodec=None, lignes_tva=[{"taux": "19", "base_ht": "1000", "montant_tva": "190"}], total_tva="190", total_ttc="1191")
    assert valider(v, CTX).statut is S.VALIDE_AUTO


def test_ligne_tva_incoherente():
    v = facture(lignes_tva=[{"taux": "19", "base_ht": "900", "montant_tva": "180.000"}, {"taux": "7", "base_ht": "100", "montant_tva": "7.070"}])
    assert C.TVA_LIGNE_INCOHERENTE in codes(valider(v, CTX))


def test_total_tva_different_des_lignes():
    assert C.TOTAL_TVA_INCOHERENT in codes(valider(facture(total_tva="179.000", total_ttc="1190.000"), CTX))


def test_base_tva_incluant_fodec_acceptee():
    v = facture(lignes_tva=[{"taux": "19", "base_ht": "909.000", "montant_tva": "172.710"}, {"taux": "7", "base_ht": "101.000", "montant_tva": "7.070"}])
    assert valider(v, CTX).statut is S.VALIDE_AUTO


def test_taux_inconnu():
    ctx = CTX.model_copy(update={"fiscal": ContexteFiscal(taux_tva=frozenset({Decimal(19), Decimal(7), Decimal(0)}))})
    assert C.TAUX_TVA_INCONNU in codes(valider(facture(lignes_tva=[{"taux": "13", "base_ht": "1000", "montant_tva": "130"}], total_tva="130", fodec=None, total_ttc="1131"), ctx))


def test_timbre_absent_est_un_avertissement():
    r = valider(facture(timbre_fiscal=None, total_ttc="1189.780"), CTX)
    assert codes(r) == {C.TIMBRE_ABSENT} and r.statut is S.VALIDE_AUTO


def test_fodec_partiel_avertissement():
    r = valider(facture(fodec="4.000", lignes_tva=[{"taux": "19", "base_ht": "1000", "montant_tva": "190.000"}], total_tva="190", total_ttc="1195.000"), CTX)
    assert C.FODEC_INCOHERENT in codes(r)
    assert all(a.severite is Severite.AVERTISSEMENT for a in r.anomalies)


def test_retenue_a_la_source_hors_ttc():
    ok = facture(retenue_source_taux="1.5", retenue_source_montant="17.862", net_a_payer="1172.918")
    assert valider(ok, CTX).statut is S.VALIDE_AUTO
    faux = facture(retenue_source_montant="17.862", net_a_payer="1190.780")
    assert C.NET_A_PAYER_INCOHERENT in codes(valider(faux, CTX))


@pytest.mark.parametrize(
    ("modifs", "code"),
    [
        ({"fournisseur_matricule": None}, C.CHAMP_OBLIGATOIRE_ABSENT),
        ({"numero_facture": None}, C.CHAMP_OBLIGATOIRE_ABSENT),
        ({"date_facture": None}, C.CHAMP_OBLIGATOIRE_ABSENT),
        ({"total_ttc": None}, C.CHAMP_OBLIGATOIRE_ABSENT),
        ({"date_facture": "2027-01-15"}, C.DATE_FUTURE),
        ({"client_matricule": "1111111AAM000"}, C.MATRICULE_CLIENT_DIFFERENT),
        ({"fournisseur_matricule": "7654321BAM000"}, C.MATRICULE_INVALIDE),
    ],
)
def test_regles_bloquantes(modifs, code):
    r = valider(facture(**modifs), CTX)
    assert code in codes(r) and r.statut is S.A_VERIFIER


def test_doublon_et_devise():
    import uuid

    ctx = CTX.model_copy(update={"doublon_de": uuid.uuid4(), "devise_detectee": "EUR"})
    assert {C.DOUBLON_POSSIBLE, C.DEVISE_NON_GEREE} <= codes(valider(facture(), ctx))


def test_extraction_confiance_faible_bloque():
    r = valider_extraction(facture_extraite(), CTX.model_copy(update={"matricule_societe": None}))
    faibles = [a for a in r.anomalies if a.code is C.CONFIANCE_FAIBLE]
    assert [a.champ for a in faibles] == ["lignes_tva.19.montant_tva"]
    assert r.statut is S.A_VERIFIER and r.confiance_min == 0.7


def test_extraction_par_llm_toujours_relue():
    from ocr_contracts.enums import SourceChamp

    r = valider(facture(), CTX, confiances={"total_ttc": 0.99}, sources={"total_ttc": SourceChamp.LLM})
    assert C.EXTRACTION_LLM in codes(r) and r.statut is S.A_VERIFIER


def test_avoir_memes_regles():
    assert valider(facture(type_document="AVOIR"), CTX).statut is S.VALIDE_AUTO
