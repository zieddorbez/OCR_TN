from datetime import date
from decimal import Decimal

import pytest

from ocr_worker.extraction.normalize import (
    corriger_confusions,
    devise_etrangere,
    normaliser_texte,
    trouver_dates,
    trouver_montants,
    trouver_taux,
)


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("1 190,780", "1190.780"),
        ("1.190,780 DT", "1190.780"),
        ("1,190.780", "1190.780"),
        ("1190.780", "1190.780"),
        ("1190,78", "1190.780"),  # 2 décimales : complété au millime
        ("1 000", "1000.000"),
        ("1,000", "1.000"),  # timbre : millimes, pas mille
        ("1.190.780", "1190.780"),
        ("1 190,780 TND", "1190.780"),
        ("1O0,5OO", "100.500"),  # O lus à la place de 0
        ("Total 1 l90,78O", "1190.780"),
        ("۱٬۱۹۰٫۷۸۰", "1190.780"),  # chiffres et séparateurs arabes
    ],
)
def test_montants_tunisiens(texte, attendu):
    assert [str(m.valeur) for m in trouver_montants(texte)] == [attendu]


@pytest.mark.parametrize("texte", ["19%", "19,00 %", "30/11/2026", "FA-2026/0042", "B0123456789", "1,190,78"])
def test_pas_un_montant(texte):
    assert trouver_montants(texte) == []


def test_quantite_sans_decimales_signalee():
    (m,) = trouver_montants("50")
    assert m.valeur == Decimal(50) and not m.a_decimales


def test_taux():
    assert trouver_taux("TVA 19% / 7 %, 13,00%") == [Decimal(19), Decimal(7), Decimal(13)]


def test_dates():
    texte = "Tunis le 30/11/2026, échéance 1er décembre 2026, réf 05-01-27, ISO 2026-12-31"
    assert [d.valeur for d in trouver_dates(texte)] == [
        date(2026, 11, 30), date(2027, 1, 5), date(2026, 12, 31), date(2026, 12, 1)
    ]
    assert trouver_dates("31/02/2026") == []
    assert trouver_dates("تونس في 15 جانفي 2026")[0].valeur == date(2026, 1, 15)


def test_normalisation_texte():
    assert normaliser_texte("Total H.T. : N° Échéance") == "total h t n echeance"
    assert normaliser_texte("المجموع بإعتبار الأداءات") == "المجموع باعتبار الاداءات"


def test_confusions_limitees_aux_nombres():
    assert corriger_confusions("TOTAL lO0,5O") == "TOTAL 100,50"
    assert corriger_confusions("SOS Total") == "SOS Total"


def test_devise():
    assert devise_etrangere("Total 100,00 €") == "EUR"
    assert devise_etrangere("Total 100,000 DT") is None
