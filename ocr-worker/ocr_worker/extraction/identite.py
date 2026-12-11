"""Champs d'identité : matricules fiscaux, RNE, numéro, dates, raison sociale."""

from __future__ import annotations

import re
from datetime import date

from ocr_contracts.identifiants import MatriculeInvalide, normaliser_matricule

from ocr_worker.extraction.document import Bloc, Candidat, DocumentIndex, meilleurs
from ocr_worker.extraction.normalize import corriger_confusions, trouver_dates

# --- matricule fiscal ---------------------------------------------------------
# 7 chiffres, clé, code TVA, catégorie, 3 chiffres d'établissement ; séparés
# ou non par / . - ou espaces. L'OCR confond souvent 0/O et 1/I dans la partie
# numérique : `corriger_confusions` ne touche que les mots numériques, donc on
# corrige aussi les 7 premiers et 3 derniers caractères capturés.
_MF = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<num>[0-9OIl]{6,7})\s?[/.\-]?\s?"  # 6 : zéro de tête omis à l'impression
    r"(?P<cle>[A-Za-z])\s?[/.\-]?\s?"
    r"(?P<tva>[A-Za-z])\s?[/.\-]?\s?"
    r"(?P<cat>[A-Za-z])\s?[/.\-]?\s?"
    r"(?P<etab>[0-9OIl]{3})"
    r"(?![A-Za-z0-9])"
)
# Identifiant court (7 chiffres + clé), fréquent sur les tickets et petites factures.
_MF_COURT = re.compile(r"(?<![A-Za-z0-9])(?P<num>\d{7})\s?[/.\-]?\s?(?P<cle>[A-Za-z])(?![A-Za-z0-9])")

_CHIFFRES_OCR = str.maketrans({"O": "0", "I": "1", "l": "1"})


def matricules_du_bloc(texte: str) -> list[tuple[str, str]]:
    """(matricule canonique, fragment brut) trouvés dans un texte."""
    trouves = []
    for m in _MF.finditer(texte):
        brut = (
            m.group("num").translate(_CHIFFRES_OCR)
            + m.group("cle") + m.group("tva") + m.group("cat")
            + m.group("etab").translate(_CHIFFRES_OCR)
        )
        try:
            trouves.append((normaliser_matricule(brut), m.group(0)))
        except MatriculeInvalide:
            continue
    return trouves


def _contexte_client(index: DocumentIndex, bloc: Bloc) -> bool:
    """Le bloc est-il dans le cadre « client » (libellé client sur le bloc,
    à sa gauche sur la ligne, ou dans les 3 lignes au-dessus, même colonne) ?"""
    if "client" in bloc.libelles:
        return True
    for b in index.blocs_page(bloc.page):
        if "client" not in b.libelles:
            continue
        meme_colonne = abs(b.bbox.x0 - bloc.bbox.x0) < 0.08 or (
            b.bbox.x0 < bloc.bbox.x1 and bloc.bbox.x0 < b.bbox.x1
        )
        if b.ligne == bloc.ligne or (meme_colonne and 0 <= bloc.ligne - b.ligne <= 3):
            return True
    return False


def extraire_matricules(
    index: DocumentIndex, matricule_societe: str | None
) -> tuple[Candidat[str] | None, Candidat[str] | None]:
    """(fournisseur, client).

    1. Le matricule égal à celui de la société (connu) est le client.
    2. Sinon, un matricule dans le cadre « client » est le client.
    3. Le fournisseur est le premier matricule restant (en-tête en haut de
       page 1) ; un libellé MF sur le bloc ou juste avant augmente la confiance.
    """
    occurrences: list[tuple[str, str, Bloc]] = []
    for bloc in index.blocs:
        texte = corriger_confusions(bloc.texte)
        for mf, brut in matricules_du_bloc(texte):
            occurrences.append((mf, brut, bloc))
    if not occurrences:
        return None, None

    societe_court = matricule_societe[:8] if matricule_societe else None
    client: Candidat[str] | None = None
    fournisseurs: list[Candidat[str]] = []
    for mf, brut, bloc in occurrences:
        libelle = "matricule" in bloc.libelles or any(
            "matricule" in v.libelles for v in index.meme_ligne(bloc) if v.bbox.x1 <= bloc.bbox.x0
        )
        base = (0.97 if libelle else 0.88) * bloc.confiance
        if brut.replace(" ", "")[6:7].isalpha():
            base *= 0.95  # 6 chiffres complétés : interprétation, légère décote
        est_client = (societe_court is not None and mf[:8] == societe_court) or (
            societe_court is None and _contexte_client(index, bloc)
        )
        cand = Candidat(mf, base, bloc.bbox, brut, "matricule")
        if est_client:
            if client is None:
                client = cand
        elif not _contexte_client(index, bloc) or societe_court is not None:
            fournisseurs.append(cand)

    # Premier dans l'ordre de lecture (page, ligne, x) : l'en-tête du fournisseur.
    fournisseurs.sort(key=lambda c: (c.bbox.page, c.bbox.y0, c.bbox.x0) if c.bbox else (99, 1, 1))
    fournisseur = fournisseurs[0] if fournisseurs else None
    if fournisseur and len({c.valeur for c in fournisseurs}) > 1:
        # Plusieurs matricules fournisseurs possibles : on garde le premier
        # mais on laisse le comptable confirmer.
        fournisseur = Candidat(
            fournisseur.valeur, min(fournisseur.score, 0.7), fournisseur.bbox,
            fournisseur.texte_brut, fournisseur.origine,
        )
    return fournisseur, client


# --- RNE --------------------------------------------------------------------

_RNE = re.compile(r"(?<![A-Za-z0-9])([A-Z]?\s?\d[\d\s/]{5,18}\d)(?![A-Za-z0-9])")


def _lire_rne(texte: str) -> list[tuple[str, str]]:
    if _MF.search(texte):  # ne pas prendre le matricule pour un RNE
        texte = _MF.sub(" ", texte)
    return [(re.sub(r"\s", "", m.group(1)), m.group(1)) for m in _RNE.finditer(texte)]


def extraire_rne(index: DocumentIndex) -> Candidat[str] | None:
    cands: list[Candidat[str]] = []
    for bloc in index.avec_libelle("rne"):
        cands += index.valeurs_pres_de(bloc, _lire_rne, dessous=False, max_droite=1)
    top = meilleurs(cands, 1)
    return top[0] if top else None


# --- numéro de facture --------------------------------------------------------

_NUMERO_APRES = re.compile(
    r"(?:N\s?[°ºo]|No\.?|Num(?:éro|ero)?\.?|Nr\.?|رقم|عدد)\s*[:.#]?\s*"
    r"(?P<num>[A-Za-z0-9][A-Za-z0-9/\-_.]{0,40}\d[A-Za-z0-9/\-_]*)",
    re.IGNORECASE,
)
_NUMERO_SEUL = re.compile(r"^\s*[:#]?\s*(?P<num>[A-Za-z0-9][A-Za-z0-9/\-_.]{0,40}\d[A-Za-z0-9/\-_]*)")


def _lire_numero(texte: str) -> list[tuple[str, str]]:
    m = _NUMERO_APRES.search(texte) or _NUMERO_SEUL.search(texte)
    if not m:
        return []
    num = m.group("num").rstrip(".-_/")
    if trouver_dates(num) or len(num) > 40:
        return []
    return [(num, m.group(0))]


def extraire_numero(index: DocumentIndex) -> Candidat[str] | None:
    cands: list[Candidat[str]] = []
    for bloc in index.avec_libelle("numero_facture"):
        # Dans le bloc libellé, on relit le texte complet : « FACTURE N° FA-… ».
        for valeur, brut in _lire_numero(bloc.texte):
            cands.append(Candidat(valeur, 0.95 * bloc.confiance, bloc.bbox, brut, "meme_bloc"))
        cands += [
            c for c in index.valeurs_pres_de(bloc, _lire_numero, max_droite=1)
            if c.origine != "meme_bloc"
        ]
    top = meilleurs(cands, 1)
    return top[0] if top else None


# --- dates --------------------------------------------------------------------


def _lire_dates(texte: str) -> list[tuple[date, str]]:
    return [(d.valeur, texte[d.debut : d.fin] or texte) for d in trouver_dates(texte)]


def extraire_dates(index: DocumentIndex) -> tuple[Candidat[date] | None, Candidat[date] | None]:
    """(date de facture, date d'échéance)."""
    echeances: list[Candidat[date]] = []
    for bloc in index.avec_libelle("date_echeance"):
        echeances += index.valeurs_pres_de(bloc, _lire_dates, max_droite=1)
    echeance = (meilleurs(echeances, 1) or [None])[0]

    dates: list[Candidat[date]] = []
    for bloc in index.avec_libelle("date_facture"):
        dates += [
            c for c in index.valeurs_pres_de(bloc, _lire_dates, max_droite=1)
            if echeance is None or c.bbox != echeance.bbox or c.valeur != echeance.valeur
        ]
    if not dates:
        # Repli : première date du haut de la première page (« Tunis, le 30/11/2026 »).
        for bloc in index.blocs:
            if bloc.page == index.pages()[0] and bloc.bbox.y0 < 0.4:
                for valeur, brut in _lire_dates(bloc.texte):
                    if echeance is None or valeur != echeance.valeur:
                        dates.append(Candidat(valeur, 0.6 * bloc.confiance, bloc.bbox, brut, "repli"))
                if dates:
                    break
    return (meilleurs(dates, 1) or [None])[0], echeance


# --- raison sociale -------------------------------------------------------------

_FORMES = re.compile(r"\b(s\.?a\.?r\.?l|s\.?a|suarl|snc|ste|société|societe|ets|établissements)\b", re.IGNORECASE)


def extraire_raison_sociale(index: DocumentIndex, fournisseur: Candidat[str] | None) -> Candidat[str] | None:
    """Texte le plus haut (grande police) du cadre fournisseur, sans chiffres
    ni libellé. Confiance volontairement basse : champ non critique."""
    pages = index.pages()
    if not pages:
        return None
    cands = []
    for b in index.blocs_page(pages[0]):
        if b.bbox.y0 > 0.25 or b.libelles or sum(c.isdigit() for c in b.texte) > 2:
            continue
        if len(b.texte.strip()) < 3:
            continue
        score = b.bbox.hauteur * (1.5 if _FORMES.search(b.texte) else 1.0)
        if fournisseur and fournisseur.bbox and abs(b.bbox.x0 - fournisseur.bbox.x0) < 0.15:
            score *= 1.3
        cands.append((score, b))
    if not cands:
        return None
    _, bloc = max(cands, key=lambda t: t[0])
    texte = " ".join(bloc.texte.split())[:255]
    return Candidat(texte, 0.6 * bloc.confiance, bloc.bbox, bloc.texte, "entete")
