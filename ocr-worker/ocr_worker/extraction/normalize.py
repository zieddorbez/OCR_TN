"""Normalisation : texte, montants tunisiens (millimes), taux, dates.

Formes de montant rencontrées sur les factures tunisiennes :

    1 190,780   1.190,780   1,190.780   1190.780   1190,78   1 000   1190,780 DT

Règle : le DERNIER séparateur `.` ou `,` suivi de 1 à 3 chiffres est le
séparateur décimal (les millimes rendent « 190,780 » = 190,780 DT, jamais
190 780) ; les autres séparateurs (espace, point, virgule) groupent par 3.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from ocr_contracts.money import arrondir_dt

from ocr_worker.ocr.texte import chiffres_ascii

# --- texte ------------------------------------------------------------------

_PONCTUATION = re.compile(r"[^\w%]+", re.UNICODE)
_TATWEEL = "ـ"


def normaliser_texte(texte: str) -> str:
    """Minuscules, sans accents ni harakat, ponctuation -> espace.

    « Total H.T. : » -> « total h t » ; « N° » -> « n ».
    """
    texte = chiffres_ascii(texte).replace(_TATWEEL, "").replace("°", " ").replace("º", " ")
    decompose = unicodedata.normalize("NFKD", texte.casefold())
    sans_marques = "".join(c for c in decompose if not unicodedata.combining(c))
    # Variantes de alef / yeh / teh marbuta : on unifie pour le lexique arabe.
    sans_marques = sans_marques.translate(str.maketrans("أإآىة", "ااايه"))
    return " ".join(_PONCTUATION.sub(" ", sans_marques).split())


# --- confusions OCR dans les nombres -----------------------------------------

# B et D sont exclus : « B0123456789 » (RNE) ou « DT » ne sont pas des nombres.
_CONFUSIONS = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "S": "5"})
_CARACTERES_NUMERIQUES = set("0123456789.,'\u00a0\u202f-") | set("OolI|S")
_SEPARATEURS_ARABES = str.maketrans({"\u066b": ",", "\u066c": " "})  # ٫ décimal, ٬ milliers


def corriger_confusions(texte: str) -> str:
    """O→0, l/I/|→1, S→5, mais seulement dans un mot fait de chiffres et de
    ces caractères (« 1O0,5OO » -> « 100,500 » ; « Total », « SOS » intacts)."""
    texte = chiffres_ascii(texte).translate(_SEPARATEURS_ARABES)
    mots = texte.split(" ")
    for i, mot in enumerate(mots):
        if mot and any(c.isdigit() for c in mot) and set(mot) <= _CARACTERES_NUMERIQUES:
            mots[i] = mot.translate(_CONFUSIONS)
    return " ".join(mots)


# --- montants ----------------------------------------------------------------

_SEP_MILLIERS = r"[   .,']"
_MONTANT = re.compile(
    r"(?<![\w.,/-])"
    r"(?P<signe>-)?"
    r"(?P<entier>\d{1,3}(?:" + _SEP_MILLIERS + r"\d{3})+|\d+)"
    r"(?:(?P<dec_sep>[.,])(?P<dec>\d{1,3}))?"
    r"(?![\d/]|[.,]\d)"
    r"(?!\s?%)"
)
_DEVISES_ETRANGERES = re.compile(r"(€|\beur(?:o?s)?\b|\$|\busd\b|\bgbp\b|£)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class MontantLu:
    valeur: Decimal
    debut: int
    fin: int
    texte: str
    a_decimales: bool  # « 1 190,780 » oui ; « 50 » non (probablement une quantité)


def _vers_decimal(entier: str, dec: str | None) -> Decimal | None:
    chiffres = re.sub(r"\D", "", entier)
    try:
        valeur = Decimal(f"{chiffres}.{(dec or '').ljust(3, '0')}") if dec else Decimal(chiffres)
    except InvalidOperation:
        return None
    return arrondir_dt(valeur)


def trouver_montants(texte: str) -> list[MontantLu]:
    """Tous les montants d'un texte, hors pourcentages et dates."""
    source = corriger_confusions(texte)
    resultats: list[MontantLu] = []
    for m in _MONTANT.finditer(source):
        entier, dec_sep, dec = m.group("entier"), m.group("dec_sep"), m.group("dec")
        groupes = re.findall(_SEP_MILLIERS, entier)
        if dec_sep is not None and dec_sep in groupes:
            continue  # « 1,190,78 » : séparateur ambigu, on ne devine pas
        if dec is None and groupes and groupes[-1] in ".,":
            # « 1,190 » ou « 1.190.780 » : le dernier séparateur est décimal
            # (millimes), pas un séparateur de milliers.
            coupe = entier.rfind(groupes[-1])
            entier, dec, dec_sep = entier[:coupe], entier[coupe + 1 :], groupes[-1]
            groupes = groupes[:-1]
        valeur = _vers_decimal(entier, dec)
        if valeur is None or valeur >= Decimal("1e11"):
            continue
        if m.group("signe"):
            valeur = -valeur
        resultats.append(
            MontantLu(valeur, m.start(), m.end(), m.group(0).strip(), a_decimales=dec is not None)
        )
    return resultats


def devise_etrangere(texte: str) -> str | None:
    m = _DEVISES_ETRANGERES.search(texte)
    if not m:
        return None
    jeton = m.group(1).casefold()
    return {"€": "EUR", "$": "USD", "£": "GBP"}.get(jeton, jeton.upper()[:3])


# --- taux --------------------------------------------------------------------

_TAUX = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s?%")


def trouver_taux(texte: str) -> list[Decimal]:
    resultats = []
    for m in _TAUX.finditer(corriger_confusions(texte)):
        try:
            resultats.append(Decimal(m.group(1).replace(",", ".")).normalize())
        except InvalidOperation:
            continue
    return resultats


# --- dates -------------------------------------------------------------------

_MOIS = {
    "janvier": 1, "janv": 1, "jan": 1, "fevrier": 2, "fevr": 2, "fev": 2, "mars": 3,
    "avril": 4, "avr": 4, "mai": 5, "juin": 6, "juillet": 7, "juil": 7, "aout": 8,
    "septembre": 9, "sept": 9, "sep": 9, "octobre": 10, "oct": 10, "novembre": 11, "nov": 11,
    "decembre": 12, "dec": 12,
    # Mois tunisiens (calendrier grégorien, noms d'origine latine).
    "جانفي": 1, "فيفري": 2, "مارس": 3, "افريل": 4, "ماي": 5, "جوان": 6, "جويليه": 7,
    "اوت": 8, "سبتمبر": 9, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}
_DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})\s?[/\-.]\s?(\d{1,2})\s?[/\-.]\s?(\d{4}|\d{2})(?!\d)")
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_LETTRES = re.compile(
    r"(?<!\d)(\d{1,2})(?:er)?\s+(" + "|".join(sorted(_MOIS, key=len, reverse=True)) + r")\s+(\d{4})"
)


@dataclass(frozen=True, slots=True)
class DateLue:
    valeur: date
    debut: int
    fin: int


def _date(a: int, m: int, j: int) -> date | None:
    if a < 100:
        a += 2000
    try:
        d = date(a, m, j)
    except ValueError:
        return None
    return d if 1990 <= d.year <= 2100 else None


def trouver_dates(texte: str) -> list[DateLue]:
    brut = corriger_confusions(texte)
    resultats: list[DateLue] = []
    for m in _DATE_ISO.finditer(brut):
        if d := _date(int(m.group(1)), int(m.group(2)), int(m.group(3))):
            resultats.append(DateLue(d, m.start(), m.end()))
    for m in _DATE_NUM.finditer(brut):
        if any(r.debut <= m.start() < r.fin for r in resultats):
            continue
        if d := _date(int(m.group(3)), int(m.group(2)), int(m.group(1))):  # jj/mm/aaaa
            resultats.append(DateLue(d, m.start(), m.end()))
    norm = normaliser_texte(brut)
    for m in _DATE_LETTRES.finditer(norm):
        if d := _date(int(m.group(3)), _MOIS[m.group(2)], int(m.group(1))):
            resultats.append(DateLue(d, len(brut), len(brut)))  # position inconnue : en fin
    return sorted(resultats, key=lambda r: r.debut)
