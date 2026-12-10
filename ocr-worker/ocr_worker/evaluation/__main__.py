"""CLI du banc d'évaluation (voir docs/evaluation.md)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from ocr_worker.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ocr_worker.evaluation")
    sub = parser.add_subparsers(dest="commande", required=True)
    gen = sub.add_parser("generer", help="écrit le corpus synthétique (avec vérités)")
    gen.add_argument("dossier", type=Path)
    ev = sub.add_parser("evaluer", help="évalue un corpus")
    ev.add_argument("corpus", type=Path)
    ev.add_argument("-o", "--sortie", type=Path, help="rapport JSON")
    ev.add_argument("--markdown", type=Path, help="rapport Markdown")
    ev.add_argument("--seuil", type=float, default=0.85)
    ev.add_argument("--societe-matricule", help="matricule de la société destinataire (défaut)")
    ev.add_argument("--date-reference", type=date.fromisoformat, default=date.today(),
                    help="« aujourd'hui » pour la règle des dates futures (AAAA-MM-JJ)")
    ev.add_argument("--max-faux-auto", type=int,
                    help="code de sortie 1 si plus de N factures fausses sont validées automatiquement")
    args = parser.parse_args(argv)

    if args.commande == "generer":
        from ocr_worker.evaluation.synthetique import ecrire_corpus

        print(f"{ecrire_corpus(args.dossier)} documents écrits dans {args.dossier}")
        return 0

    from ocr_worker.evaluation.banc import evaluer_piece
    from ocr_worker.evaluation.rapport import agreger, markdown
    from ocr_worker.evaluation.verite import parcourir_corpus

    pieces, avertissements = parcourir_corpus(args.corpus)
    for a in avertissements:
        print(f"avertissement : {a}", file=sys.stderr)
    if not pieces:
        print("aucune pièce évaluable", file=sys.stderr)
        return 2
    settings = Settings()
    if args.societe_matricule:
        from ocr_contracts.identifiants import normaliser_matricule

        args.societe_matricule = normaliser_matricule(args.societe_matricule)
    resultats = []
    for i, piece in enumerate(pieces, 1):
        r = evaluer_piece(piece, settings, args.date_reference, args.societe_matricule, args.seuil)
        etat = r.erreur or f"{r.statut} {'exacte' if r.exacte else 'écarts'}{' FAUX AUTO' if r.faux_auto() else ''}"
        print(f"[{i}/{len(pieces)}] {piece.fichier.name} : {etat} ({r.duree_s} s)", file=sys.stderr)
        resultats.append(r)

    rapport = agreger(resultats, args.seuil)
    texte = markdown(rapport)
    print(texte)
    if args.sortie:
        args.sortie.write_text(json.dumps(rapport, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(texte, encoding="utf-8")
    if args.max_faux_auto is not None and rapport["global"]["faux_auto"] > args.max_faux_auto:
        print(f"ÉCHEC : {rapport['global']['faux_auto']} faux auto > {args.max_faux_auto}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
