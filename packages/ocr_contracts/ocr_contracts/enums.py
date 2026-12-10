"""Énumérations partagées (valeurs stables : elles sont stockées en base)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class StatutDocument(StrEnum):
    EN_ATTENTE_FICHIER = "EN_ATTENTE_FICHIER"  # URL d'upload émise, fichier pas encore reçu
    EN_FILE = "EN_FILE"  # dans la file Celery
    EN_COURS = "EN_COURS"  # pris par un worker
    VALIDE_AUTO = "VALIDE_AUTO"  # équilibré + confiance > seuil
    A_VERIFIER = "A_VERIFIER"  # anomalies à revoir par le comptable
    VALIDE = "VALIDE"  # validé (ou corrigé puis validé) par le comptable
    ERREUR = "ERREUR"  # échec technique (fichier illisible, délai dépassé…)


TRANSITIONS: Final[dict[StatutDocument, frozenset[StatutDocument]]] = {
    StatutDocument.EN_ATTENTE_FICHIER: frozenset({StatutDocument.EN_FILE, StatutDocument.ERREUR}),
    StatutDocument.EN_FILE: frozenset({StatutDocument.EN_COURS, StatutDocument.ERREUR}),
    # EN_COURS -> EN_COURS : reprise après la mort d'un worker (re-livraison).
    StatutDocument.EN_COURS: frozenset(
        {
            StatutDocument.EN_COURS,
            StatutDocument.VALIDE_AUTO,
            StatutDocument.A_VERIFIER,
            StatutDocument.ERREUR,
        }
    ),
    StatutDocument.VALIDE_AUTO: frozenset(
        {StatutDocument.VALIDE, StatutDocument.A_VERIFIER, StatutDocument.EN_FILE}
    ),
    StatutDocument.A_VERIFIER: frozenset(
        {StatutDocument.VALIDE, StatutDocument.A_VERIFIER, StatutDocument.EN_FILE}
    ),
    StatutDocument.VALIDE: frozenset({StatutDocument.A_VERIFIER}),  # réouverture explicite
    StatutDocument.ERREUR: frozenset({StatutDocument.EN_FILE}),  # relance
}


def transition_autorisee(de: StatutDocument, vers: StatutDocument) -> bool:
    return vers in TRANSITIONS[de]


class TypeDocument(StrEnum):
    FACTURE = "FACTURE"
    AVOIR = "AVOIR"  # montants saisis positifs, le signe est appliqué en comptabilité


class SourceChamp(StrEnum):
    PDF_NATIF = "PDF_NATIF"  # couche texte du PDF (fiable)
    OCR = "OCR"  # regex + logique spatiale sur le texte OCR
    MODELE_FOURNISSEUR = "MODELE_FOURNISSEUR"  # zone apprise (mémoire fournisseur)
    LLM = "LLM"  # repli Ollama
    CALCUL = "CALCUL"  # déduit (ex. total TVA = somme des lignes)
    MANUEL = "MANUEL"  # saisi / corrigé par le comptable


class SourceTexte(StrEnum):
    PDF_NATIF = "PDF_NATIF"
    OCR = "OCR"


class Ecriture(StrEnum):
    LATIN = "LATIN"
    ARABE = "ARABE"


class Severite(StrEnum):
    BLOQUANTE = "BLOQUANTE"  # empêche VALIDE_AUTO
    AVERTISSEMENT = "AVERTISSEMENT"  # signalée, n'empêche pas VALIDE_AUTO


class CodeAnomalie(StrEnum):
    CHAMP_OBLIGATOIRE_ABSENT = "CHAMP_OBLIGATOIRE_ABSENT"
    CONFIANCE_FAIBLE = "CONFIANCE_FAIBLE"
    EQUILIBRE_TTC = "EQUILIBRE_TTC"  # HT + FODEC + ΣTVA + droit conso + timbre != TTC
    TVA_LIGNE_INCOHERENTE = "TVA_LIGNE_INCOHERENTE"  # (base + FODEC) × taux != TVA de la ligne
    TOTAL_TVA_INCOHERENT = "TOTAL_TVA_INCOHERENT"  # Σ lignes != total TVA imprimé
    TOTAL_HT_INCOHERENT = "TOTAL_HT_INCOHERENT"  # Σ bases != total HT
    TAUX_TVA_INCONNU = "TAUX_TVA_INCONNU"  # taux non en vigueur à la date de facture
    FODEC_INCOHERENT = "FODEC_INCOHERENT"  # FODEC != 1 % du HT
    TIMBRE_ABSENT = "TIMBRE_ABSENT"
    TIMBRE_MONTANT_INATTENDU = "TIMBRE_MONTANT_INATTENDU"
    NET_A_PAYER_INCOHERENT = "NET_A_PAYER_INCOHERENT"  # TTC − RS != net à payer
    MATRICULE_INVALIDE = "MATRICULE_INVALIDE"
    MATRICULE_CLIENT_DIFFERENT = (
        "MATRICULE_CLIENT_DIFFERENT"  # facture adressée à une autre société
    )
    DATE_INVALIDE = "DATE_INVALIDE"
    DATE_FUTURE = "DATE_FUTURE"
    DOUBLON_POSSIBLE = "DOUBLON_POSSIBLE"  # même fournisseur + même numéro
    DEVISE_NON_GEREE = "DEVISE_NON_GEREE"
    EXTRACTION_LLM = "EXTRACTION_LLM"  # valeur issue du LLM seul : relecture obligatoire


class CodeParametreFiscal(StrEnum):
    TVA_TAUX = "TVA_TAUX"  # plusieurs valeurs simultanées (19, 13, 7, 0)
    TIMBRE_FISCAL = "TIMBRE_FISCAL"  # montant en DT
    FODEC_TAUX = "FODEC_TAUX"  # en %
