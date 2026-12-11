import pytest
from pydantic import BaseModel, ValidationError

from ocr_contracts.identifiants import (
    MatriculeFiscal,
    MatriculeInvalide,
    formater_matricule,
    identifiant_court,
    normaliser_matricule,
)


@pytest.mark.parametrize(
    "texte",
    [
        "1234567APM000",
        "1234567/A/P/M/000",
        "1234567 / A / P / M / 000",
        "1234567-A-P-M-000",
        "1234567 apm 000",
        "1234567A/P/M/000",
        "1234567.A.P.M.000",
    ],
)
def test_formes_imprimees(texte):
    assert normaliser_matricule(texte) == "1234567APM000"


@pytest.mark.parametrize(
    "texte",
    [
        "12345/A/P/M/000",  # 5 chiffres
        "12345678/A/P/M/000",  # 8 chiffres
        "1234567/A/X/M/000",  # code TVA inconnu
        "1234567/A/P/Z/000",  # code catégorie inconnu
        "1234567/A/P/M/00",  # établissement sur 2 chiffres
        "1234567/1/P/M/000",  # clé numérique
        "",
    ],
)
def test_formes_refusees(texte):
    with pytest.raises(MatriculeInvalide):
        normaliser_matricule(texte)


@pytest.mark.parametrize("texte", ["012325J/A/M/000", "012325 J A M 000", "012325JAM000"])
def test_six_chiffres_zero_de_tete_omis(texte):
    assert normaliser_matricule(texte) == "0012325JAM000"


def test_formatage_et_identifiant_court():
    assert formater_matricule("1234567APM000") == "1234567/A/P/M/000"
    assert identifiant_court("1234567/a") == "1234567A"
    assert identifiant_court("1234567/A/P/M/000") is None


def test_type_pydantic():
    class F(BaseModel):
        mf: MatriculeFiscal

    assert F(mf="1234567/b/a/e/001").mf == "1234567BAE001"
    with pytest.raises(ValidationError):
        F(mf="1234567/A/P/M")
