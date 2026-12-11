from datetime import date
from decimal import Decimal

import httpx
from blocs import ENTETE, page, resultat
from ocr_contracts.enums import CodeAnomalie, SourceChamp, SourceTexte, StatutDocument
from ocr_contracts.schemas import BBox
from ocr_contracts.schemas.fournisseur import ProfilFournisseur, ZonesModele
from ocr_contracts.validation import ContexteValidation, valider_extraction
from synthetique import facture_pdf

from ocr_worker.config import Settings
from ocr_worker.extraction import ContexteExtraction, extraire
from ocr_worker.extraction.document import DocumentIndex
from ocr_worker.extraction.llm import ClientOllama
from ocr_worker.extraction.memoire import ModeleConnu, apprendre, empreinte_mise_en_page
from ocr_worker.lecture import lire_document

SOCIETE = "7654321BAM000"
CTX_V = ContexteValidation(matricule_societe=SOCIETE, aujourd_hui=date(2026, 12, 10))


def valeurs(r):
    return {chemin: c.valeur for chemin, c in r.facture.iter_champs()}


def test_pdf_natif_bout_en_bout():
    lecture = lire_document(facture_pdf(), "application/pdf", Settings(precharger_modeles=False))
    r = extraire(lecture.resultat, ContexteExtraction(matricule_societe=SOCIETE))
    v = valeurs(r)
    assert v["fournisseur_matricule"] == "1234567APM000"
    assert v["client_matricule"] == SOCIETE
    assert v["numero_facture"] == "FA-2026/0042"
    assert v["date_facture"] == date(2026, 11, 30)
    assert v["fournisseur_rne"] == "B0123456789"
    # « Total HT » existe aussi en en-tête de colonne (450,000 dessous) :
    # la réconciliation choisit le vrai total.
    assert (v["total_ht"], v["fodec"], v["total_tva"], v["timbre_fiscal"], v["total_ttc"]) == (
        Decimal("1000.000"), Decimal("10.000"), Decimal("179.780"), Decimal("1.000"), Decimal("1190.780"),
    )
    assert v["lignes_tva.19.montant_tva"] == Decimal("172.710")
    assert v["lignes_tva.7.montant_tva"] == Decimal("7.070")
    assert r.facture.total_ttc.source is SourceChamp.PDF_NATIF
    assert r.facture.total_tva.source is SourceChamp.CALCUL
    assert r.equilibre
    assert valider_extraction(r.facture, CTX_V).statut is StatutDocument.VALIDE_AUTO


def _scan(totaux, conf=0.97):
    return resultat(page([*ENTETE, *totaux], conf=conf))


TOTAUX_TABLEAU = [
    (0.30, [("Désignation", 0.08, 0.3), ("Total HT", 0.75, 0.85)]),
    (0.33, [("Béton prêt à l'emploi", 0.08, 0.4), ("2 000,000", 0.75, 0.85)]),
    (0.60, [("Taux", 0.40, 0.45), ("Base", 0.55, 0.62), ("TVA", 0.75, 0.8)]),
    (0.62, [("19%", 0.40, 0.45), ("2 020,000", 0.55, 0.65), ("383,800", 0.75, 0.83)]),
    (0.70, [("Total H.T.", 0.55, 0.68), ("2 000,000", 0.75, 0.85)]),
    (0.72, [("FODEC", 0.55, 0.62), ("20,000", 0.75, 0.82)]),
    (0.74, [("Total TVA", 0.55, 0.65), ("383,800", 0.75, 0.83)]),
    (0.76, [("Timbre", 0.55, 0.62), ("1,000", 0.75, 0.8)]),
    (0.78, [("Net à payer TTC", 0.55, 0.7), ("2 404,800", 0.75, 0.86)]),
]


def test_recap_tva_base_incluant_fodec():
    r = extraire(_scan(TOTAUX_TABLEAU), ContexteExtraction(matricule_societe=SOCIETE))
    v = valeurs(r)
    assert v["lignes_tva.19.base_ht"] == Decimal("2020.000")  # HT + FODEC
    assert v["lignes_tva.19.montant_tva"] == Decimal("383.800")
    assert v["total_ttc"] == Decimal("2404.800") and r.equilibre
    assert r.facture.total_ttc.source is SourceChamp.OCR
    assert valider_extraction(r.facture, CTX_V).statut is StatutDocument.VALIDE_AUTO


def test_ocr_bruite_et_cachet_fait_baisser_la_confiance():
    totaux = [
        (0.70, [("Total HT :", 0.55, 0.65), ("1 5OO,OOO", 0.75, 0.85)]),
        (0.72, [("TVA 19 %", 0.55, 0.65), ("285,0O0", 0.75, 0.83)]),
        (0.74, [("Timbre fiscal", 0.55, 0.66), ("1,000", 0.75, 0.8)]),
        (0.76, [("TOTAL T.T.C", 0.55, 0.66), ("1 786,000@0.55", 0.75, 0.86)]),  # sous le cachet
    ]
    r = extraire(_scan(totaux), ContexteExtraction(matricule_societe=SOCIETE))
    assert r.facture.total_ht.valeur == Decimal("1500.000")
    assert r.facture.total_ttc.valeur == Decimal("1786.000") and r.equilibre
    assert r.facture.fodec is None
    res = valider_extraction(r.facture, CTX_V)
    assert res.statut is StatutDocument.A_VERIFIER
    assert [(a.code, a.champ) for a in res.anomalies] == [(CodeAnomalie.CONFIANCE_FAIBLE, "total_ttc")]


def test_libelles_arabes_valeur_a_gauche():
    totaux = [
        (0.70, [("1 000,000", 0.20, 0.3), ("المجموع دون اعتبار الأداء", 0.6, 0.9)]),
        (0.72, [("190,000", 0.20, 0.3), ("الأداء على القيمة المضافة 19%", 0.6, 0.9)]),
        (0.74, [("1,000", 0.20, 0.3), ("معلوم الطابع", 0.6, 0.9)]),
        (0.76, [("1 191,000", 0.20, 0.3), ("المجموع باعتبار الأداءات", 0.6, 0.9)]),
    ]
    r = extraire(_scan(totaux), ContexteExtraction(matricule_societe=SOCIETE))
    v = valeurs(r)
    assert (v["total_ht"], v["timbre_fiscal"], v["total_ttc"]) == (
        Decimal("1000.000"), Decimal("1.000"), Decimal("1191.000")
    )
    assert v["lignes_tva.19.montant_tva"] == Decimal("190.000")


def test_desequilibre_detecte():
    totaux = [
        (0.70, [("Total HT", 0.55, 0.65), ("1 000,000", 0.75, 0.85)]),
        (0.72, [("TVA 19%", 0.55, 0.65), ("190,000", 0.75, 0.83)]),
        (0.76, [("Total TTC", 0.55, 0.66), ("1 290,000", 0.75, 0.86)]),
    ]
    r = extraire(_scan(totaux), ContexteExtraction(matricule_societe=SOCIETE))
    assert not r.equilibre
    codes = {a.code for a in valider_extraction(r.facture, CTX_V).anomalies}
    assert CodeAnomalie.EQUILIBRE_TTC in codes


# Totaux en colonnes (libellés sur une ligne, montants dessous), comme sur les
# factures éditées par WinDev ; données fictives.
ENTETE_COLONNES = [
    (0.05, [("ATELIER DU SAHEL SARL", 0.08, 0.5)]),
    (0.08, [("Code TVA 012345K/A/M/000", 0.17, 0.36)]),   # 6 chiffres : zéro omis
    (0.20, [("FACTURE N°: 8812", 0.04, 0.26)]),
    (0.24, [("Sousse , Le", 0.05, 0.16), ("15/06/2026", 0.16, 0.25)]),
    (0.25, [("CODE TVA :", 0.54, 0.63), ("7654321BAM000", 0.70, 0.85)]),
]
TOTAUX_COLONNES = [
    (0.80, [("TOTAL HT", 0.07, 0.15), ("FODEC", 0.23, 0.29), ("BASE TVA", 0.36, 0.45),
            ("TOTAL TVA 19%", 0.49, 0.62), ("Timbre Fiscal", 0.65, 0.76), ("Total TTC", 0.81, 0.91)]),
    (0.815, [("2 000,000", 0.07, 0.155), ("20,000", 0.225, 0.29), ("2 020,000", 0.36, 0.45),
             ("383,800", 0.51, 0.59), ("1,000", 0.68, 0.72), ("2 404,800", 0.83, 0.93)]),
]


def test_totaux_en_colonnes_base_tva_distincte_et_tva_dessous():
    r = extraire(resultat(page([*ENTETE_COLONNES, *TOTAUX_COLONNES], source=SourceTexte.PDF_NATIF)),
                 ContexteExtraction(matricule_societe=SOCIETE))
    v = valeurs(r)
    # « BASE TVA » n'est plus pris pour le total TVA ; la TVA 19 % est lue sous son libellé.
    assert v["lignes_tva.19.montant_tva"] == Decimal("383.800")
    assert v["total_tva"] == Decimal("383.800")
    assert (v["total_ht"], v["fodec"], v["timbre_fiscal"], v["total_ttc"]) == (
        Decimal("2000.000"), Decimal("20.000"), Decimal("1.000"), Decimal("2404.800"))
    assert r.equilibre
    # Matricule imprimé sur 6 chiffres, complété ; client reconnu par le matricule de la société
    assert v["fournisseur_matricule"] == "0012345KAM000"
    assert 0.85 <= r.facture.fournisseur_matricule.confiance < 0.97
    assert v["client_matricule"] == SOCIETE
    # « Sousse , Le » suivi de la date : libellé de date, plus le repli à 0,6
    assert v["date_facture"] == date(2026, 6, 15) and r.facture.date_facture.confiance > 0.85


def test_libelles_base_tva_et_date_lieu():
    from ocr_worker.extraction.lexique import libelles_presents
    from ocr_worker.extraction.normalize import normaliser_texte

    def cles(texte):
        return [c for c, _ in libelles_presents(normaliser_texte(texte))]

    assert cles("BASE TVA") == ["base_tva"] and cles("Assiette de la TVA") == ["base_tva"]
    assert "total_tva" in cles("TOTAL TVA 19%") and "total_tva" in cles("TVA 7 %")
    assert "date_facture" in cles("Tunis, le 30/11/2026") and "date_facture" in cles("Ariana , Le")
    assert "date_facture" not in cles("Livré le 12/05/2026")
    assert "date_facture" not in cles("Arrêtée la présente facture à la somme de")


def test_client_et_fournisseur_sans_matricule_societe():
    r = extraire(_scan(TOTAUX_TABLEAU), ContexteExtraction())
    assert r.facture.fournisseur_matricule.valeur == "1234567APM000"
    assert r.facture.client_matricule.valeur == SOCIETE


def test_matricule_lu_avec_confusions_ocr():
    entete = [(0.08, [("MF:I234567 / A / P / M / OOO", 0.08, 0.4)])]
    r = extraire(resultat(page(entete)), ContexteExtraction(matricule_societe=SOCIETE))
    assert r.facture.fournisseur_matricule.valeur == "1234567APM000"


def test_retenue_a_la_source():
    totaux = [
        (0.70, [("Total HT", 0.55, 0.65), ("1 000,000", 0.75, 0.85)]),
        (0.72, [("TVA 19%", 0.55, 0.65), ("190,000", 0.75, 0.83)]),
        (0.74, [("Timbre", 0.55, 0.66), ("1,000", 0.75, 0.8)]),
        (0.76, [("Total TTC", 0.55, 0.66), ("1 191,000", 0.75, 0.86)]),
        (0.78, [("Retenue à la source 1,5%", 0.55, 0.7), ("17,865", 0.75, 0.83)]),
        (0.80, [("Net à payer", 0.55, 0.66), ("1 173,135", 0.75, 0.86)]),
    ]
    r = extraire(_scan(totaux), ContexteExtraction(matricule_societe=SOCIETE))
    v = valeurs(r)
    assert v["retenue_source_taux"] == Decimal("1.5")
    assert v["retenue_source_montant"] == Decimal("17.865")
    assert v["net_a_payer"] == Decimal("1173.135")
    assert v["total_ttc"] == Decimal("1191.000")
    assert valider_extraction(r.facture, CTX_V).statut is StatutDocument.VALIDE_AUTO


def test_devise_etrangere_signalee():
    totaux = [(0.76, [("Total TTC", 0.55, 0.66), ("1 191,000 EUR", 0.75, 0.86)])]
    assert extraire(_scan(totaux), ContexteExtraction()).devise_detectee == "EUR"


def test_pdf_natif_avoir():
    entete = [(0.14, [("FACTURE D'AVOIR N° AV-12", 0.6, 0.9)])]
    r = extraire(resultat(page(entete, source=SourceTexte.PDF_NATIF)), ContexteExtraction())
    assert r.facture.type_document.valeur.value == "AVOIR"
    assert r.facture.numero_facture.valeur == "AV-12"


# --- mémoire fournisseur -------------------------------------------------------

# Mise en page « exotique » : le TTC est libellé « Montant global », inconnu du lexique.
EXOTIQUE = [
    (0.70, [("Total HT", 0.55, 0.65), ("1 000,000", 0.75, 0.85)]),
    (0.72, [("TVA 19%", 0.55, 0.65), ("190,000", 0.75, 0.83)]),
    (0.74, [("Timbre", 0.55, 0.66), ("1,000", 0.75, 0.8)]),
    (0.76, [("Montant global", 0.55, 0.68), ("1 191,000", 0.75, 0.86)]),
]


def test_memoire_fournisseur_apprend_puis_lit():
    premier = extraire(_scan(EXOTIQUE), ContexteExtraction(matricule_societe=SOCIETE))
    assert premier.facture.total_ttc is None  # libellé inconnu
    # Le comptable désigne la zone du TTC dans l'écran de validation.
    zone_ttc = BBox(page=1, x0=0.75, y0=0.76, x1=0.86, y1=0.778)
    index = DocumentIndex(_scan(EXOTIQUE))
    zones, corrigees = apprendre(ZonesModele(), {"total_ttc": zone_ttc}, index)
    assert corrigees == 0 and zones.root["total_ttc"].nb_confirmations == 1

    modele = ModeleConnu(
        id=__import__("uuid").uuid4(), empreinte=empreinte_mise_en_page(index),
        zones=zones, profil=ProfilFournisseur(),
    )
    vus = []

    def modeles(matricule):
        vus.append(matricule)
        return [modele]

    second = extraire(_scan(EXOTIQUE), ContexteExtraction(matricule_societe=SOCIETE, modeles=modeles))
    assert vus == ["1234567APM000"]
    assert second.facture.total_ttc.valeur == Decimal("1191.000")
    assert second.facture.total_ttc.source is SourceChamp.MODELE_FOURNISSEUR
    assert second.modele_id == modele.id and second.equilibre

    # Nouvelle validation au même endroit : une confirmation de plus.
    zones2, _ = apprendre(zones, {"total_ttc": zone_ttc}, index)
    assert zones2.root["total_ttc"].nb_confirmations == 2


def test_memoire_ancre_suit_le_decalage():
    index = DocumentIndex(_scan(TOTAUX_TABLEAU))
    zone = BBox(page=1, x0=0.75, y0=0.78, x1=0.86, y1=0.798)
    zones, _ = apprendre(ZonesModele(), {"total_ttc": zone}, index)
    assert zones.root["total_ttc"].ancre_texte == "net a payer ttc"
    # Facture suivante : 3 lignes d'articles de plus, tout le bloc descend de 0,06.
    decale = [(y + 0.06 if y >= 0.6 else y, segs) for y, segs in TOTAUX_TABLEAU]
    modele = ModeleConnu(id=__import__("uuid").uuid4(), empreinte="x", zones=zones, profil=ProfilFournisseur())
    r = extraire(_scan(decale), ContexteExtraction(matricule_societe=SOCIETE, modeles=[modele]))
    assert r.facture.total_ttc.valeur == Decimal("2404.800")
    assert abs(r.facture.total_ttc.bbox.y0 - 0.84) < 1e-6


def test_zone_contredite_par_le_comptable():
    index = DocumentIndex(_scan(EXOTIQUE))
    ancienne = BBox(page=1, x0=0.75, y0=0.70, x1=0.85, y1=0.718)
    zones, _ = apprendre(ZonesModele(), {"total_ttc": ancienne}, index)
    nouvelle = BBox(page=1, x0=0.75, y0=0.76, x1=0.86, y1=0.778)
    zones, corrigees = apprendre(zones, {"total_ttc": nouvelle}, index)
    assert corrigees == 1
    assert zones.root["total_ttc"].nb_echecs == 1 and zones.root["total_ttc"].bbox == nouvelle


# --- repli LLM ------------------------------------------------------------------


def _ollama(reponse: dict, appels: list):
    import json

    def handler(request: httpx.Request) -> httpx.Response:
        appels.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(reponse)}})

    return ClientOllama("http://ollama:11434", "qwen2.5:7b-instruct", transport=httpx.MockTransport(handler))


def test_llm_complete_le_champ_manquant_et_force_la_relecture():
    appels: list = []
    llm = _ollama({"total_ttc": "1 191,000", "total_ht": "1000,000", "numero_facture": ""}, appels)
    r = extraire(_scan(EXOTIQUE), ContexteExtraction(matricule_societe=SOCIETE, llm=llm))
    assert len(appels) == 1
    corps = appels[0]
    assert corps["format"]["type"] == "object" and corps["options"]["temperature"] == 0
    assert "Montant global" in corps["messages"][1]["content"]
    assert r.llm_utilise and r.equilibre
    assert r.facture.total_ttc.valeur == Decimal("1191.000")
    assert r.facture.total_ttc.source is SourceChamp.LLM and r.facture.total_ttc.confiance == 0.5
    assert r.facture.total_ttc.bbox is not None  # retrouvée dans le texte
    assert r.facture.total_ht.source is SourceChamp.OCR  # la valeur des règles reste
    codes = {a.code for a in valider_extraction(r.facture, CTX_V).anomalies}
    assert CodeAnomalie.EXTRACTION_LLM in codes


def test_llm_valeur_inventee_ignoree():
    appels: list = []
    llm = _ollama({"total_ttc": "9 999,000"}, appels)
    r = extraire(_scan(EXOTIQUE), ContexteExtraction(matricule_societe=SOCIETE, llm=llm))
    assert r.facture.total_ttc is None and not r.llm_utilise


def test_llm_non_appele_si_tout_va_bien():
    appels: list = []
    llm = _ollama({}, appels)
    extraire(_scan(TOTAUX_TABLEAU), ContexteExtraction(matricule_societe=SOCIETE, llm=llm))
    assert appels == []


def test_llm_indisponible_ne_bloque_pas():
    def panne(request):
        raise httpx.ConnectError("refusé", request=request)

    llm = ClientOllama("http://ollama:11434", "m", transport=httpx.MockTransport(panne))
    r = extraire(_scan(EXOTIQUE), ContexteExtraction(llm=llm))
    assert r.facture.total_ttc is None and not r.llm_utilise
