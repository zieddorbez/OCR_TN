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
        "123456/A/P/M/000",  # 6 chiffres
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
