"""Moteur de validation comptable (Python pur, sans dépendance lourde).

Utilisé par le worker après extraction ET par l'API après une correction du
comptable : les mêmes règles, au millime, partout.

Équation centrale (tolérance 0,005 DT) :

    Total HT + FODEC + Σ TVA + droit de consommation + timbre == Total TTC

La retenue à la source est hors TTC : net à payer = TTC − RS.

Statut : VALIDE_AUTO si aucune anomalie BLOQUANTE (ce qui inclut : équation
exacte, champs critiques présents et confiance > seuil), sinon A_VERIFIER.
Les anomalies AVERTISSEMENT sont affichées sans empêcher VALIDE_AUTO.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ocr_contracts.enums import CodeAnomalie, Severite, SourceChamp, StatutDocument
from ocr_contracts.money import TOLERANCE_EQUILIBRE, ZERO_DT, arrondir_dt, somme
from ocr_contracts.schemas import Anomalie, FactureExtraite, FactureValeurs, ResultatValidation
from ocr_contracts.schemas.facture import CHAMPS_CRITIQUES, chemin_ligne_tva

TOLERANCE_LIGNE = Decimal("0.010")  # arrondis par article cumulés sur une ligne de TVA
CENT = Decimal(100)

B, A = Severite.BLOQUANTE, Severite.AVERTISSEMENT
C = CodeAnomalie


class ContexteFiscal(BaseModel):
    """Paramètres légaux en vigueur à la date de la facture (table parametre_fiscal)."""

    model_config = ConfigDict(frozen=True)

    taux_tva: frozenset[Decimal] = frozenset(
        {Decimal(19), Decimal(13), Decimal(7), Decimal(0)}
    )
    timbre: Decimal | None = Decimal("1.000")
    fodec_taux: Decimal | None = Decimal(1)


class ContexteValidation(BaseModel):
    model_config = ConfigDict(frozen=True)

    fiscal: ContexteFiscal = Field(default_factory=ContexteFiscal)
    matricule_societe: str | None = None  # forme canonique
    doublon_de: UUID | None = None  # autre document même fournisseur + même numéro
    devise_detectee: str | None = None  # ex. "EUR" repéré par l'extraction
    aujourd_hui: date = Field(default_factory=date.today)
    seuil_confiance: float = 0.85


def _fmt(d: Decimal | None) -> str | None:
    return None if d is None else format(d, "f")


def _proche(a: Decimal, b: Decimal, tolerance: Decimal) -> bool:
    return abs(a - b) <= tolerance


class _Collecte:
    def __init__(self) -> None:
        self.anomalies: list[Anomalie] = []

    def ajouter(
        self,
        code: CodeAnomalie,
        severite: Severite,
        message: str,
        champ: str | None = None,
        attendu: Decimal | str | None = None,
        lu: Decimal | str | None = None,
    ) -> None:
        self.anomalies.append(
            Anomalie(
                code=code,
                severite=severite,
                champ=champ,
                message=message,
                attendu=_fmt(attendu) if isinstance(attendu, Decimal) else attendu,
                lu=_fmt(lu) if isinstance(lu, Decimal) else lu,
            )
        )


def _regles_identite(v: FactureValeurs, ctx: ContexteValidation, c: _Collecte) -> None:
    if v.fournisseur_matricule is None:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Matricule fiscal du fournisseur absent", "fournisseur_matricule")
    if (
        v.client_matricule
        and ctx.matricule_societe
        and v.client_matricule[:8] != ctx.matricule_societe[:8]  # identifiant + clé
    ):
        c.ajouter(
            C.MATRICULE_CLIENT_DIFFERENT, B,
            "La facture est adressée à une autre société",
            "client_matricule", ctx.matricule_societe, v.client_matricule,
        )
    if (
        v.fournisseur_matricule
        and ctx.matricule_societe
        and v.fournisseur_matricule[:8] == ctx.matricule_societe[:8]
    ):
        c.ajouter(
            C.MATRICULE_INVALIDE, B,
            "Le matricule lu comme fournisseur est celui de la société (inversion client/fournisseur ?)",
            "fournisseur_matricule",
        )
    if not v.numero_facture:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Numéro de facture absent", "numero_facture")
    if ctx.doublon_de is not None:
        c.ajouter(
            C.DOUBLON_POSSIBLE, B,
            "Une pièce du même fournisseur avec le même numéro existe déjà",
            "numero_facture", attendu=str(ctx.doublon_de),
        )
    if ctx.devise_detectee and ctx.devise_detectee != "TND":
        c.ajouter(C.DEVISE_NON_GEREE, B, f"Devise {ctx.devise_detectee} : saisie manuelle requise")


def _regles_dates(v: FactureValeurs, ctx: ContexteValidation, c: _Collecte) -> None:
    if v.date_facture is None:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Date de facture absente", "date_facture")
        return
    if v.date_facture > ctx.aujourd_hui:
        c.ajouter(C.DATE_FUTURE, B, "Date de facture dans le futur", "date_facture", lu=v.date_facture.isoformat())
    if v.date_echeance and v.date_echeance < v.date_facture:
        c.ajouter(
            C.DATE_INVALIDE, A, "Échéance antérieure à la date de facture", "date_echeance",
            lu=v.date_echeance.isoformat(),
        )


def _regles_tva(v: FactureValeurs, ctx: ContexteValidation, c: _Collecte) -> Decimal | None:
    """Contrôle les lignes de TVA. Renvoie Σ TVA retenue pour l'équation."""
    fodec_taux = ctx.fiscal.fodec_taux or ZERO_DT
    avec_fodec = (v.fodec or ZERO_DT) > 0

    for ligne in v.lignes_tva:
        if ligne.taux not in ctx.fiscal.taux_tva:
            c.ajouter(
                C.TAUX_TVA_INCONNU, B, f"Taux de TVA {ligne.taux} % non en vigueur à cette date",
                chemin_ligne_tva(ligne.taux, "taux"), lu=ligne.taux,
            )
        if ligne.base_ht is not None and ligne.montant_tva is not None:
            sans = arrondir_dt(ligne.base_ht * ligne.taux / CENT)
            avec = arrondir_dt(ligne.base_ht * (1 + fodec_taux / CENT) * ligne.taux / CENT)
            ok = _proche(ligne.montant_tva, sans, TOLERANCE_LIGNE) or (
                avec_fodec and _proche(ligne.montant_tva, avec, TOLERANCE_LIGNE)
            )
            if not ok:
                c.ajouter(
                    C.TVA_LIGNE_INCOHERENTE, B,
                    f"TVA {ligne.taux} % : base × taux ne correspond pas au montant",
                    chemin_ligne_tva(ligne.taux, "montant_tva"),
                    attendu=avec if avec_fodec else sans, lu=ligne.montant_tva,
                )

    somme_lignes = (
        somme([ligne.montant_tva for ligne in v.lignes_tva])
        if v.lignes_tva and all(ligne.montant_tva is not None for ligne in v.lignes_tva)
        else None
    )
    if (
        v.total_tva is not None
        and somme_lignes is not None
        and not _proche(v.total_tva, somme_lignes, TOLERANCE_EQUILIBRE)
    ):
        c.ajouter(
            C.TOTAL_TVA_INCOHERENT, B, "Total TVA ≠ somme des lignes de TVA",
            "total_tva", somme_lignes, v.total_tva,
        )

    bases = [ligne.base_ht for ligne in v.lignes_tva]
    if v.total_ht is not None and bases and all(b is not None for b in bases):
        sb = somme(bases)
        # La base TVA imprimée inclut parfois le FODEC.
        if not (
            _proche(sb, v.total_ht, TOLERANCE_LIGNE)
            or _proche(sb, v.total_ht + (v.fodec or ZERO_DT), TOLERANCE_LIGNE)
        ):
            c.ajouter(
                C.TOTAL_HT_INCOHERENT, B, "Somme des bases TVA ≠ total HT",
                "total_ht", sb, v.total_ht,
            )
    return v.total_tva if v.total_tva is not None else somme_lignes


def _regles_taxes(v: FactureValeurs, ctx: ContexteValidation, c: _Collecte) -> None:
    if v.fodec and v.total_ht is not None and ctx.fiscal.fodec_taux is not None:
        attendu = arrondir_dt(v.total_ht * ctx.fiscal.fodec_taux / CENT)
        if not _proche(v.fodec, attendu, TOLERANCE_LIGNE):
            c.ajouter(
                C.FODEC_INCOHERENT, A,
                f"FODEC ≠ {ctx.fiscal.fodec_taux} % du HT (applicable à une partie des produits ?)",
                "fodec", attendu, v.fodec,
            )
    if ctx.fiscal.timbre is not None:
        if v.timbre_fiscal is None or v.timbre_fiscal == 0:
            c.ajouter(C.TIMBRE_ABSENT, A, "Timbre fiscal absent", "timbre_fiscal", ctx.fiscal.timbre)
        elif v.timbre_fiscal != ctx.fiscal.timbre:
            c.ajouter(
                C.TIMBRE_MONTANT_INATTENDU, A, "Montant du timbre fiscal inhabituel",
                "timbre_fiscal", ctx.fiscal.timbre, v.timbre_fiscal,
            )


def _equation(
    v: FactureValeurs, somme_tva: Decimal | None, c: _Collecte
) -> Decimal | None:
    if v.total_ht is None:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Total HT absent", "total_ht")
    if v.total_ttc is None:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Total TTC absent", "total_ttc")
    if somme_tva is None and v.total_ht is not None and v.total_ttc is not None:
        c.ajouter(C.CHAMP_OBLIGATOIRE_ABSENT, B, "Montant de TVA absent", "total_tva")
    if v.total_ht is None or v.total_ttc is None or somme_tva is None:
        return None
    calcule = somme(
        [v.total_ht, v.fodec, somme_tva, v.droit_consommation, v.timbre_fiscal]
    )
    ecart = arrondir_dt(calcule - v.total_ttc)
    if abs(ecart) > TOLERANCE_EQUILIBRE:
        c.ajouter(
            C.EQUILIBRE_TTC, B,
            f"HT + FODEC + TVA + droits + timbre = {_fmt(calcule)} ≠ TTC (écart {_fmt(ecart)})",
            "total_ttc", calcule, v.total_ttc,
        )
    return ecart


def _regles_reglement(v: FactureValeurs, c: _Collecte) -> None:
    if v.total_ttc is None:
        return
    rs = v.retenue_source_montant or ZERO_DT
    if v.net_a_payer is not None and not _proche(v.net_a_payer, v.total_ttc - rs, TOLERANCE_EQUILIBRE):
        c.ajouter(
            C.NET_A_PAYER_INCOHERENT, B, "Net à payer ≠ TTC − retenue à la source",
            "net_a_payer", arrondir_dt(v.total_ttc - rs), v.net_a_payer,
        )
    if v.retenue_source_taux is not None and v.retenue_source_montant is not None:
        sur_ttc = arrondir_dt(v.total_ttc * v.retenue_source_taux / CENT)
        sur_ht = arrondir_dt((v.total_ht or ZERO_DT) * v.retenue_source_taux / CENT)
        if not (
            _proche(v.retenue_source_montant, sur_ttc, TOLERANCE_LIGNE)
            or _proche(v.retenue_source_montant, sur_ht, TOLERANCE_LIGNE)
        ):
            c.ajouter(
                C.NET_A_PAYER_INCOHERENT, A,
                "Montant de retenue à la source ≠ taux × TTC (ni × HT)",
                "retenue_source_montant", sur_ttc, v.retenue_source_montant,
            )


def _regles_confiance(
    confiances: Mapping[str, float],
    sources: Mapping[str, SourceChamp],
    ctx: ContexteValidation,
    c: _Collecte,
) -> float | None:
    critiques = {
        chemin: conf
        for chemin, conf in confiances.items()
        if chemin in CHAMPS_CRITIQUES or chemin.startswith("lignes_tva.")
    }
    for chemin, conf in sorted(critiques.items()):
        if conf < ctx.seuil_confiance:
            c.ajouter(
                C.CONFIANCE_FAIBLE, B, f"Lecture incertaine ({conf:.0%})", chemin,
                attendu=f">{ctx.seuil_confiance:.0%}", lu=f"{conf:.0%}",
            )
    for chemin, source in sorted(sources.items()):
        if source is SourceChamp.LLM:
            c.ajouter(C.EXTRACTION_LLM, B, "Valeur proposée par l'IA : relecture obligatoire", chemin)
    return min(critiques.values()) if critiques else None


def valider(
    valeurs: FactureValeurs,
    ctx: ContexteValidation,
    confiances: Mapping[str, float] | None = None,
    sources: Mapping[str, SourceChamp] | None = None,
) -> ResultatValidation:
    c = _Collecte()
    _regles_identite(valeurs, ctx, c)
    _regles_dates(valeurs, ctx, c)
    somme_tva = _regles_tva(valeurs, ctx, c)
    _regles_taxes(valeurs, ctx, c)
    ecart = _equation(valeurs, somme_tva, c)
    _regles_reglement(valeurs, c)
    confiance_min = _regles_confiance(confiances or {}, sources or {}, ctx, c)

    bloquante = any(a.severite is B for a in c.anomalies)
    return ResultatValidation(
        statut=StatutDocument.A_VERIFIER if bloquante else StatutDocument.VALIDE_AUTO,
        anomalies=c.anomalies,
        ecart_ttc=ecart,
        confiance_min=confiance_min,
    )


def valider_extraction(extraite: FactureExtraite, ctx: ContexteValidation) -> ResultatValidation:
    """Validation d'une sortie de pipeline : valeurs + confiance + source."""
    champs = dict(extraite.iter_champs())
    return valider(
        extraite.valeurs(),
        ctx,
        confiances={k: ch.confiance for k, ch in champs.items()},
        sources={k: ch.source for k, ch in champs.items()},
    )


def valider_correction(valeurs: FactureValeurs, ctx: ContexteValidation) -> ResultatValidation:
    """Validation d'une saisie du comptable : confiance réputée totale."""
    return valider(valeurs, ctx)
