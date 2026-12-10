"""Banc d'évaluation : vérités, comparaison, agrégats, CLI (PDF natif : sans modèles OCR)."""

import json
from datetime import date
from decimal import Decimal

import pytest

from ocr_worker.config import Settings
from ocr_worker.evaluation.__main__ import main
from ocr_worker.evaluation.banc import ResultatPiece, evaluer_piece
from ocr_worker.evaluation.comparaison import ResultatChamp
from ocr_worker.evaluation.rapport import agreger, markdown
from ocr_worker.evaluation.synthetique import SOCIETE_MATRICULE, VERITE, facture_pdf
from ocr_worker.evaluation.verite import Piece, VeriteInvalide, charger_verite, parcourir_corpus

JOUR = date(2026, 12, 10)


def test_verite_normalisee_et_partielle():
    v = charger_verite({**VERITE, "fournisseur_rne": None, "_etiquettes": ["x"], "_societe_matricule": SOCIETE_MATRICULE})
    assert v.attendus["fournisseur_matricule"] == "1234567APM000"
    assert v.attendus["total_ttc"] == Decimal("1190.780")
    assert v.attendus["fournisseur_rne"] is None  # null : doit être absent
    assert "lignes_tva.19.montant_tva" in v.attendus
    assert "lignes_tva.19.base_ht" not in v.attendus  # clé absente : non évalué
    assert "date_echeance" not in v.attendus
    assert v.taux == {Decimal(19), Decimal(7)}
    assert v.societe_matricule == "7654321BAM000"


@pytest.mark.parametrize("brut", [{"total_tcc": "1"}, {"total_ttc": "abc"}, {"_societe_matricule": "123"}])
def test_verite_invalide(brut):
    with pytest.raises(VeriteInvalide):
        charger_verite(brut)


def _piece(tmp_path, verite, nom="f.pdf"):
    f = tmp_path / nom
    f.write_bytes(facture_pdf())
    return Piece(f, "application/pdf", charger_verite(verite))


def test_pdf_natif_exact_et_valide_auto(tmp_path):
    r = evaluer_piece(_piece(tmp_path, {**VERITE, "_societe_matricule": SOCIETE_MATRICULE}), Settings(), JOUR)
    assert r.erreur is None
    assert r.statut == "VALIDE_AUTO"
    assert r.exacte, [c for c in r.champs if c.verdict != "correct"]
    assert not r.faux_auto()
    assert r.statut_par_seuil[0.5] == "VALIDE_AUTO"
    assert r.sources_texte == ["PDF_NATIF"]


def test_ecarts_detectes_et_faux_auto(tmp_path):
    # Vérité volontairement différente du document : le banc doit le voir.
    verite = {**VERITE, "total_ttc": "1191.780", "date_echeance": "2026-12-31",
              "lignes_tva": [{"taux": "19", "montant_tva": "172.710"}],
              "_societe_matricule": SOCIETE_MATRICULE}
    r = evaluer_piece(_piece(tmp_path, verite), Settings(), JOUR)
    verdicts = {c.chemin: c.verdict for c in r.champs}
    assert verdicts["total_ttc"] == "faux"
    assert verdicts["date_echeance"] == "manquant"
    assert verdicts["lignes_tva.7.taux"] == "en_trop"  # taux lu absent de la vérité
    assert r.statut == "VALIDE_AUTO" and r.faux_auto()


def _resultat(nom, statut, verdicts, etiquettes=("photo",), conf=0.9):
    champs = [ResultatChamp(ch, v, "1", "1" if v == "correct" else "2", conf, "OCR") for ch, v in verdicts.items()]
    return ResultatPiece(nom, list(etiquettes), 1.0, statut=statut, champs=champs,
                         statut_par_seuil={0.5: "VALIDE_AUTO", 0.95: "A_VERIFIER"})


def test_agregats():
    pieces = [
        _resultat("a", "VALIDE_AUTO", {"total_ttc": "correct", "numero_facture": "correct"}),
        _resultat("b", "VALIDE_AUTO", {"total_ttc": "faux", "numero_facture": "correct"}, ("scan",), 0.97),
        _resultat("c", "A_VERIFIER", {"total_ttc": "manquant", "fournisseur_rne": "faux"}),
        ResultatPiece("d", ["photo"], 2.0, erreur="DocumentIllisible: vide"),
    ]
    r = agreger(pieces)
    assert r["global"] == {"documents": 4, "erreurs": 1, "valide_auto": 0.5, "faux_auto": 1,
                           "documents_exacts": 0.25, "champs_corrects": 0.5, "duree_moyenne_s": 1.25}
    assert r["par_champ"]["total_ttc"] == {"n": 3, "correct": 1, "faux": 1, "manquant": 1, "precision": 0.3333}
    assert next(iter(r["par_champ"])) == "fournisseur_rne"  # le moins bon d'abord
    assert r["par_etiquette"]["scan"]["faux_auto"] == 1
    tranche = next(c for c in r["calibrage"] if c["confiance"].startswith("[0.95"))
    assert tranche == {"confiance": "[0.95 ; 1.00]", "champs": 2, "justes": 0.5}
    s = {x["seuil"]: x for x in r["seuils"]}
    assert s[0.5]["faux_auto"] == 2 and s[0.95]["valide_auto"] == 0.0
    md = markdown(r)
    assert "Faux auto 🔴" in md and "| b | VALIDE_AUTO | total_ttc | faux | 1 → 2 | 0.97 |" in md


def test_cli_generer_evaluer_et_seuil_bloquant(tmp_path, capsys):
    corpus = tmp_path / "c"
    corpus.mkdir()
    (corpus / "bon.pdf").write_bytes(facture_pdf())
    (corpus / "bon.pdf.attendu.json").write_text(json.dumps({**VERITE, "_societe_matricule": SOCIETE_MATRICULE}))
    (corpus / "sans_verite.pdf").write_bytes(b"%PDF")
    pieces, avertissements = parcourir_corpus(corpus)
    assert [p.fichier.name for p in pieces] == ["bon.pdf"] and "sans_verite.pdf" in avertissements[0]

    sortie = tmp_path / "r.json"
    assert main(["evaluer", str(corpus), "-o", str(sortie), "--date-reference", "2026-12-10", "--max-faux-auto", "0"]) == 0
    assert json.loads(sortie.read_text())["global"]["documents_exacts"] == 1.0

    (corpus / "bon.pdf.attendu.json").write_text(json.dumps({**VERITE, "total_ht": "999.000"}))
    assert main(["evaluer", str(corpus), "--date-reference", "2026-12-10", "--max-faux-auto", "0"]) == 1
    assert "ÉCHEC" in capsys.readouterr().err


def test_generer(tmp_path):
    assert main(["generer", str(tmp_path / "g")]) == 0
    pieces, avertissements = parcourir_corpus(tmp_path / "g")
    assert len(pieces) == 7 and not avertissements
