"""Agrégation des résultats du banc et rendu JSON / Markdown."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from ocr_worker.evaluation.banc import SEUILS, ResultatPiece

TRANCHES = ((0.0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 0.95), (0.95, 1.0001))


def _taux(n: int, total: int) -> float | None:
    return round(n / total, 4) if total else None


def _resume(pieces: list[ResultatPiece]) -> dict[str, Any]:
    lues = [p for p in pieces if p.erreur is None]
    champs = [c for p in lues for c in p.champs]
    return {
        "documents": len(pieces),
        "erreurs": len(pieces) - len(lues),
        "valide_auto": _taux(sum(p.auto() for p in lues), len(pieces)),
        "faux_auto": sum(p.faux_auto() for p in lues),
        "documents_exacts": _taux(sum(p.exacte for p in lues), len(pieces)),
        "champs_corrects": _taux(sum(c.verdict == "correct" for c in champs), len(champs)),
        "duree_moyenne_s": round(sum(p.duree_s for p in pieces) / len(pieces), 2) if pieces else None,
    }


def agreger(pieces: list[ResultatPiece], seuil: float = 0.85) -> dict[str, Any]:
    lues = [p for p in pieces if p.erreur is None]

    par_champ: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for p in lues:
        for c in p.champs:
            cle = "lignes_tva.*." + c.chemin.rsplit(".", 1)[1] if c.chemin.startswith("lignes_tva.") else c.chemin
            par_champ[cle][c.verdict] += 1
            par_champ[cle]["n"] += 1
    champs = {
        k: {**v, "precision": _taux(v.get("correct", 0), v["n"])}
        for k, v in sorted(par_champ.items(), key=lambda kv: (kv[1].get("correct", 0) / kv[1]["n"], kv[0]))
    }

    par_etiquette: dict[str, list[ResultatPiece]] = defaultdict(list)
    for p in pieces:
        for e in p.etiquettes or ["(sans étiquette)"]:
            par_etiquette[e].append(p)

    # Calibrage : la confiance annoncée prédit-elle la justesse ?
    calibrage = []
    for bas, haut in TRANCHES:
        dans = [c for p in lues for c in p.champs
                if c.confiance is not None and bas <= c.confiance < haut and c.verdict != "en_trop"]
        calibrage.append({
            "confiance": f"[{bas:.2f} ; {min(haut, 1):.2f}{']' if haut > 1 else '['}",
            "champs": len(dans),
            "justes": _taux(sum(c.verdict == "correct" for c in dans), len(dans)),
        })

    seuils = [
        {"seuil": s, "valide_auto": _taux(sum(p.auto(s) for p in lues), len(pieces)),
         "faux_auto": sum(p.faux_auto(s) for p in lues)}
        for s in SEUILS
    ]

    return {
        "seuil": seuil,
        "global": _resume(pieces),
        "par_etiquette": {e: _resume(ps) for e, ps in sorted(par_etiquette.items())},
        "par_champ": champs,
        "calibrage": calibrage,
        "seuils": seuils,
        "documents": [_document(p) for p in pieces],
    }


def _document(p: ResultatPiece) -> dict[str, Any]:
    return {
        "fichier": p.fichier,
        "etiquettes": p.etiquettes,
        "statut": p.statut,
        "faux_auto": p.faux_auto(),
        "exacte": p.exacte,
        "confiance_min": p.confiance_min,
        "sources_texte": p.sources_texte,
        "anomalies": p.anomalies,
        "duree_s": p.duree_s,
        "erreur": p.erreur,
        "ecarts": [asdict(c) for c in p.champs if c.verdict != "correct"],
    }


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.1f} %"


def _tableau(entetes: list[str], lignes: Iterable[list[Any]]) -> str:
    out = ["| " + " | ".join(entetes) + " |", "|" + "---|" * len(entetes)]
    out += ["| " + " | ".join(str(x) for x in ligne) + " |" for ligne in lignes]
    return "\n".join(out)


def markdown(r: dict[str, Any]) -> str:
    g = r["global"]
    alerte = "🔴" if g["faux_auto"] else "🟢"
    parties = [
        "## Banc d'évaluation OCR",
        f"{g['documents']} documents · {g['erreurs']} en erreur · seuil de confiance {r['seuil']}",
        _tableau(
            ["Validées auto", "Faux auto " + alerte, "Documents exacts", "Champs corrects", "Durée moy."],
            [[_pct(g["valide_auto"]), g["faux_auto"], _pct(g["documents_exacts"]),
              _pct(g["champs_corrects"]), f"{g['duree_moyenne_s']} s"]],
        ),
        "*Faux auto* : facture validée automatiquement alors qu'un champ critique est faux.",
        "### Par type de document",
        _tableau(
            ["Étiquette", "Docs", "Validées auto", "Faux auto", "Exacts", "Champs corrects"],
            [[e, v["documents"], _pct(v["valide_auto"]), v["faux_auto"], _pct(v["documents_exacts"]),
              _pct(v["champs_corrects"])] for e, v in r["par_etiquette"].items()],
        ),
        "### Par champ (du moins bon au meilleur)",
        _tableau(
            ["Champ", "Évalués", "Corrects", "Faux", "Manquants", "En trop"],
            [[k, v["n"], _pct(v["precision"]), v.get("faux", 0), v.get("manquant", 0), v.get("en_trop", 0)]
             for k, v in r["par_champ"].items()],
        ),
        "### Calibrage de la confiance",
        _tableau(["Confiance annoncée", "Champs", "Réellement justes"],
                 [[c["confiance"], c["champs"], _pct(c["justes"])] for c in r["calibrage"]]),
        "### Choix du seuil (rejoué sans refaire l'OCR)",
        _tableau(["Seuil", "Validées auto", "Faux auto"],
                 [[s["seuil"], _pct(s["valide_auto"]), s["faux_auto"]] for s in r["seuils"]]),
    ]
    ecarts = [d for d in r["documents"] if d["ecarts"] or d["erreur"]]
    if ecarts:
        lignes = []
        for d in ecarts:
            if d["erreur"]:
                lignes.append([d["fichier"], d["statut"] or "—", "erreur", d["erreur"], "", ""])
            for e in d["ecarts"]:
                conf = "—" if e["confiance"] is None else f"{e['confiance']:.2f}"
                lignes.append([d["fichier"], d["statut"], e["chemin"], e["verdict"],
                               f"{e['attendu']} → {e['obtenu']}", conf])
        parties += ["### Écarts", _tableau(["Fichier", "Statut", "Champ", "Verdict", "Attendu → lu", "Confiance"], lignes)]
    return "\n\n".join(parties) + "\n"
