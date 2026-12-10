# Banc d'évaluation de l'OCR

Mesure ce que la chaîne **lecture → extraction → validation** produit sur un corpus
de factures dont on connaît les bonnes valeurs : justesse par champ, taux de
validation automatique et surtout **faux auto** (facture validée automatiquement
alors qu'un champ critique est faux, le cas à ne jamais laisser passer).
Sans base ni file : le module `ocr_worker.evaluation` appelle directement le pipeline.

## Corpus

Un dossier (sous-dossiers acceptés) de factures `.pdf .jpg .png .heic .webp .tiff`,
chacune accompagnée de `<fichier>.attendu.json` :

```json
{
 "fournisseur_matricule": "1234567/A/P/M/000",
 "numero_facture": "FA-2026/0042",
 "date_facture": "2026-11-30",
 "total_ht": "1000.000",
 "fodec": "10.000",
 "lignes_tva": [{"taux": "19", "montant_tva": "172.710"}, {"taux": "7", "montant_tva": "7.070"}],
 "timbre_fiscal": "1.000",
 "total_ttc": "1190.780",
 "retenue_source_montant": null,
 "_etiquettes": ["photo", "arabe", "cachet"],
 "_societe_matricule": "7654321/B/A/M/000"
}
```

- Seuls les champs **présents** sont évalués ; `null` = le champ doit être absent.
- Champs possibles : ceux de `FactureValeurs` (`docs/api.md`). Montants en DT (3 décimales),
  dates ISO ; matricules sous n'importe quelle forme (normalisés comme par l'API).
- `lignes_tva` : un attribut absent d'une ligne (ex. `base_ht` non imprimée) n'est pas
  évalué ; un taux lu qui n'est pas dans la liste compte « en trop ».
- `_etiquettes` : libres, servent à ventiler les résultats (scan, photo, arabe, cachet,
  fournisseur X…). `_societe_matricule` : société destinataire (sinon `--societe-matricule`).

**Factures réelles** : ne pas les commiter. Le dossier `eval-corpus/` est ignoré par git.

## Lancer

Dans l'image du worker (modèles inclus) :

```bash
docker build -f docker/ocr-worker.Dockerfile --target test -t ocr-worker:test .
docker run --rm -v "$PWD/eval-corpus:/corpus:ro" -v "$PWD/rapport:/rapport" ocr-worker:test \
  python -m ocr_worker.evaluation evaluer /corpus -o /rapport/rapport.json --markdown /rapport/rapport.md
```

En local (modèles dans `PADDLE_PDX_CACHE_HOME`) : `python -m ocr_worker.evaluation evaluer eval-corpus`.
Corpus synthétique (même facture dégradée 7 façons) : `python -m ocr_worker.evaluation generer /tmp/corpus`.

Options : `--seuil 0.85`, `--date-reference AAAA-MM-JJ` (règle « date future »),
`--max-faux-auto N` (code de sortie 1 au-delà : garde-fou CI).

## Lire le rapport

| Section | Usage |
|---|---|
| Global / par étiquette | Taux de validation auto, faux auto, documents entièrement justes |
| Par champ | Où l'extraction se trompe : faux, manquant, en trop |
| Calibrage | La confiance annoncée prédit-elle la justesse ? (ex. « 0,85–0,95 → 97 % justes ») |
| Choix du seuil | Validations auto et faux auto pour chaque seuil, rejoués sans refaire l'OCR |
| Écarts | Chaque champ faux : attendu → lu, confiance |

Règle pour régler `seuil_confiance` : le plus bas seuil qui garde **0 faux auto** sur un
corpus représentatif ; au-delà, chaque point gagné en validation auto se paie en risque.

## CI

`.github/workflows/ocr-reel.yml` construit l'image avec les modèles (cache GitHub),
lance tous les tests dans l'image (dont `test_paddle_reel`) puis le banc sur le corpus
synthétique avec `--max-faux-auto 0`. Le rapport est dans le résumé du run et en
artefact `rapport-evaluation`. Déclenché quand `ocr-worker/`, `ocr_contracts` ou le
Dockerfile changent, ou à la main (onglet Actions → « Run workflow »).
