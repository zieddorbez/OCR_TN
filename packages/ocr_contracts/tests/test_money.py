from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from ocr_contracts.money import (
    Montant,
    MontantPositif,
    Taux,
    arrondir_dt,
    egal_au_millime,
    somme,
)


class M(BaseModel):
    m: Montant | None = None
    p: MontantPositif | None = None
    t: Taux | None = None


@pytest.mark.parametrize("entree", ["1234.567", Decimal("1234.567"), " 1234.567 "])
def test_entrees_acceptees(entree):
    assert M(m=entree).m == Decimal("1234.567")


def test_entier_et_zeros():
    assert M(m=1).m == Decimal("1.000")
    assert str(M(m="1.5").m) == "1.500"
    assert M(m="1.2340").m == Decimal("1.234")  # zéro final non significatif accepté


@pytest.mark.parametrize("entree", [1.5, 0.1, True, "abc", "", "NaN", "Infinity", "1.2345"])
def test_entrees_refusees(entree):
    with pytest.raises(ValidationError):
        M(m=entree)


def test_plafond_numeric_15_3():
    M(m="999999999999.999")
    with pytest.raises(ValidationError):
        M(m="1000000000000")


def test_positif():
    assert M(m="-5").m == Decimal("-5.000")
    with pytest.raises(ValidationError):
        M(p="-0.001")


def test_serialisation_json_en_chaine():
    assert M(m="0.1", t="19").model_dump_json(exclude_none=True) == '{"m":"0.100","t":"19.00"}'
    assert M(m="0.1").model_dump()["m"] == Decimal("0.100")  # mode python : Decimal


def test_taux():
    assert M(t="7").t == Decimal("7.00")
    for mauvais in ("101", "-1", "19.005", 19.0):
        with pytest.raises(ValidationError):
            M(t=mauvais)


def test_arrondi_demi_superieur():
    assert arrondir_dt(Decimal("0.0005")) == Decimal("0.001")
    assert arrondir_dt(Decimal("2.0004")) == Decimal("2.000")
    assert arrondir_dt(Decimal("171.0005")) == Decimal("171.001")


def test_somme_et_tolerance():
    assert somme([Decimal("0.1"), None, Decimal("0.2")]) == Decimal("0.300")
    assert egal_au_millime(Decimal("100.000"), Decimal("100.005"))
    assert not egal_au_millime(Decimal("100.000"), Decimal("100.006"))


def test_schema_json_pour_llm():
    schema = M.model_json_schema()["properties"]["m"]["anyOf"][0]
    assert schema["type"] == "string" and "pattern" in schema
