from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ocr_contracts.enums import StatutDocument as S
from ocr_contracts.enums import transition_autorisee
from ocr_contracts.schemas import (
    Anomalie,
    BBox,
    FactureExtraite,
    FactureValeurs,
    ResultatOCRBrut,
    ZonesModele,
)
from ocr_contracts.schemas.facture import CHAMPS_SIMPLES, chemin_ligne_tva

BB = {"page": 1, "x0": 0.6, "y0": 0.8, "x1": 0.9, "y1": 0.83}


def champ(valeur, confiance=0.95, source="OCR"):
    return {"valeur": valeur, "confiance": confiance, "source": source, "bbox": BB}


def facture_extraite() -> FactureExtraite:
    return FactureExtraite.model_validate(
        {
            "fournisseur_matricule": champ("1234567/A/P/M/000"),
            "numero_facture": champ("FA-2026/0042"),
            "date_facture": champ("2026-11-30"),
            "total_ht": champ("1000.000"),
            "fodec": champ("10.000"),
            "lignes_tva": [
                {"taux": champ("7"), "base_ht": champ("100.000"), "montant_tva": champ("7.070")},
                {
                    "taux": champ("19"),
                    "base_ht": champ("900.000"),
                    "montant_tva": champ("172.710", 0.7),
                },
            ],
            "total_tva": champ("179.780"),
            "timbre_fiscal": champ("1.000"),
            "total_ttc": champ("1190.780"),
        }
    )


def test_champs_paralleles_entre_les_deux_formes():
    assert set(FactureValeurs.model_fields) == set(FactureExtraite.model_fields)
    assert set(CHAMPS_SIMPLES) == set(FactureValeurs.model_fields) - {"devise", "lignes_tva"}


def test_extraite_vers_valeurs():
    f = facture_extraite()
    v = f.valeurs()
    assert v.fournisseur_matricule == "1234567APM000"
    assert v.date_facture == date(2026, 11, 30)
    assert [ligne.taux for ligne in v.lignes_tva] == [Decimal("19.00"), Decimal("7.00")]
    assert v.total_ttc == Decimal("1190.780")


def test_confiance_min_et_chemins():
    f = facture_extraite()
    assert f.confiance_min() == 0.7
    chemins = dict(f.iter_champs())
    assert "lignes_tva.19.montant_tva" in chemins
    assert chemin_ligne_tva(Decimal("7.50"), "base_ht") == "lignes_tva.7.5.base_ht"


def test_aller_retour_json_sans_perte():
    f = facture_extraite()
    assert FactureExtraite.model_validate_json(f.model_dump_json()) == f


def test_facture_desequilibree_acceptee():
    # La cohérence comptable est contrôlée à l'étape 4, pas par le schéma.
    FactureValeurs(total_ht="100", total_ttc="1")


def test_taux_en_double_refuse():
    with pytest.raises(ValidationError):
        FactureValeurs(lignes_tva=[{"taux": "19"}, {"taux": "19.00"}])


def test_devise_et_champs_inconnus_refuses():
    with pytest.raises(ValidationError):
        FactureValeurs(devise="EUR")
    with pytest.raises(ValidationError):
        FactureValeurs(total=1)


def test_bbox():
    b = BBox(**BB)
    assert round(b.largeur, 3) == 0.3
    with pytest.raises(ValidationError):
        BBox(page=1, x0=0.5, y0=0.1, x1=0.4, y1=0.2)
    with pytest.raises(ValidationError):
        BBox(page=0, x0=0, y0=0, x1=1, y1=1)


def test_zones_modele_chemins_valides():
    ZonesModele.model_validate({"lignes_tva.19.base_ht": {"bbox": BB}, "total_ttc": {"bbox": BB}})
    with pytest.raises(ValidationError):
        ZonesModele.model_validate({"champ_inconnu": {"bbox": BB}})


def test_resultat_ocr_brut():
    r = ResultatOCRBrut.model_validate(
        {
            "pipeline_version": 1,
            "duree_ms": 1200,
            "pages": [
                {
                    "numero": 1,
                    "largeur_px": 2480,
                    "hauteur_px": 3508,
                    "dpi": 300,
                    "source": "OCR",
                    "blocs": [
                        {"texte": "Total TTC", "confiance": 0.98, "bbox": BB, "ecriture": "LATIN"}
                    ],
                }
            ],
        }
    )
    assert r.pages[0].blocs[0].texte == "Total TTC"


def test_anomalie():
    a = Anomalie(code="EQUILIBRE_TTC", severite="BLOQUANTE", champ="total_ttc", message="écart")
    assert a.model_dump(mode="json")["code"] == "EQUILIBRE_TTC"


def test_transitions():
    assert transition_autorisee(S.EN_COURS, S.VALIDE_AUTO)
    assert transition_autorisee(S.EN_COURS, S.EN_COURS)  # re-livraison après crash
    assert not transition_autorisee(S.VALIDE, S.EN_COURS)
    assert not transition_autorisee(S.EN_ATTENTE_FICHIER, S.VALIDE)
    assert set(S) == set(__import__("ocr_contracts.enums").enums.TRANSITIONS)
