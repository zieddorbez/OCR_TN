# Module OCR – factures fournisseurs (Tunisie)

[![CI](https://github.com/zieddorbez/OCR_TN/actions/workflows/ci.yml/badge.svg)](https://github.com/zieddorbez/OCR_TN/actions/workflows/ci.yml)

Worker auto-hébergé qui lit, structure et valide les factures fournisseurs
(PDF natifs, scans, photos Capacitor). Déployable en local, sur serveur ou
dans le cloud avec la même image (voir `docs/deploiement-cloud.md`).

## Démarrage local

```bash
cp .env.example .env          # puis changer les mots de passe
docker compose -f docker/docker-compose.ocr.yml --env-file .env --profile infra up -d --build
docker compose -f docker/docker-compose.ocr.yml --env-file .env logs -f ocr-worker
```

Profil `llm` en plus pour Ollama + Qwen2.5-7B (GPU recommandé).

## Arborescence (livrables réalisés)

| Chemin | Rôle | Étape |
|---|---|---|
| `docker/ocr-worker.Dockerfile` | Image multi-étapes, utilisateur non-root, modèles intégrés | 1 ✅ |
| `docker/docker-compose.ocr.yml` | worker + profils `infra` / `llm` | 1 ✅ |
| `docker/seaweedfs/entrypoint.sh` | Stockage S3 auto-hébergé | 1 ✅ |
| `packages/ocr_contracts/` | Contrats partagés API ↔ worker (tâches, clés de stockage) | 1 ✅ |
| `ocr_contracts/money.py`, `identifiants.py`, `enums.py` | Montants au millime, matricule fiscal, statuts | 2 ✅ |
| `ocr_contracts/schemas/` | Schémas Pydantic v2 (facture, OCR brut, anomalies, mémoire fournisseur) | 2 ✅ |
| `ocr_contracts/db/` | Modèles SQLAlchemy (schéma `ocr`), migrations Alembic | 2 ✅ |
| `ocr-worker/ocr_worker/` | config, Celery, sondes, stockage S3, journalisation | 1 ✅ |
| `ocr-worker/ocr_worker/preprocessing/` | Chargement PDF/images, perspective, deskew, cachets, éclairage | 3 ✅ |
| `ocr-worker/ocr_worker/ocr/` | Moteur PaddleOCR fr + ar, géométrie, ordre de lecture | 3 ✅ |
| `ocr-worker/ocr_worker/lecture.py` | Orchestration : fichier -> `ResultatOCRBrut` + images de pages | 3 ✅ |
| `ocr-worker/tests/synthetique.py` | Générateur de factures de test dégradées | 3 ✅ |
| `ocr_contracts/validation.py` | Moteur de validation pur Python (équation TTC, TVA, FODEC, timbre, RS, confiance) | 4 ✅ |
| `ocr_contracts/db/requetes.py` | Requêtes partagées : paramètres fiscaux en vigueur, doublon, modèles fournisseur | 4 ✅ |
| `ocr-worker/ocr_worker/extraction/` | Montants/dates, lexique FR/AR, logique spatiale, récap TVA, réconciliation, mémoire fournisseur, repli LLM | 4 ✅ |
| `ocr-worker/ocr_worker/traitement.py`, `tasks.py`, `db.py` | Tâches `ocr.process_document` et `ocr.apprendre_correction` | 4 ✅ |
| `ocr-api/ocr_api/` | Endpoints FastAPI : dépôt présigné + SHA-256, suivi, correction revalidée, validation, relance | 5 ✅ |
| `ocr_contracts/stockage.py` | Client S3 partagé API / worker (URL de dépôt avec somme signée) | 5 ✅ |
| `docker/ocr-api.Dockerfile` | Image de l'API autonome (profil compose `api`) | 5 ✅ |
| `ocr-worker/ocr_worker/evaluation/` | Banc d'évaluation : justesse par champ, faux auto, calibrage du seuil | — |
| `ocr-web/src/api/` | Client TypeScript (types générés depuis l'OpenAPI), dépôt présigné avec progression | 6 ✅ |
| `ocr-web/src/capture/` | Capture Capacitor (appareil photo / galerie) ou fichier web, recadrage + rotation | 6 ✅ |
| `ocr-web/src/validation/` | Écran de validation : image + cadres rouge/vert, formulaire, équilibre en direct, forçage motivé | 6 ✅ |

Documentation : `docs/deploiement-cloud.md`, `docs/modele-donnees.md`, `docs/extraction-validation.md`, `docs/api.md`, `docs/frontend.md`, `docs/evaluation.md`.

## Tests

L'intégration continue (`.github/workflows/ci.yml`) lance, à chaque push sur `main` et
sur chaque pull request :

| Job | Contenu |
|---|---|
| `lint` | `ruff check` sur les trois paquets Python |
| `contrats` | tests `ocr_contracts` + migrations sur PostgreSQL 17, `migrate check` (modèles = migrations) |
| `worker-api` | tests du worker et de l'API sur PostgreSQL ; vérifie que `openapi.json` est à jour |
| `web` | types générés à jour, `typecheck`, Vitest, build de la démo |

Le test d'OCR réel (`test_paddle_reel`) est ignoré dans ce workflow ; il tourne dans
`.github/workflows/ocr-reel.yml`, qui construit l'image du worker avec les modèles et
lance aussi le banc d'évaluation (`docs/evaluation.md`).

```bash
pip install -e "packages/ocr_contracts[migrations,dev]"
OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:…@localhost:5432/compta_test \
  pytest packages/ocr_contracts   # base remise à zéro : NE PAS pointer sur une base réelle
```

### Tests de l'API

```bash
pip install -e "ocr-api[dev]" -e "ocr-worker[dev]"   # le worker sert à jouer les tâches dans les tests
OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:…@localhost:5432/compta_test pytest ocr-api
```

### Tests du frontend

```bash
cd ocr-web && npm ci
npm run typecheck && npm test        # vitest + jsdom, sans serveur
npm run gen:api                      # après un changement d'API (openapi.json exporté par scripts/exporter_openapi.py)
npm run dev                          # démo sur http://127.0.0.1:5173 (API avec OCR_AUTH=entetes)
```

### Tests du worker

```bash
pip install -e "ocr-worker[dev]" -e packages/ocr_contracts
pytest ocr-worker/tests            # OCR réel ignoré si les modèles sont absents
# Traitement complet (tâche, base, apprentissage) : PostgreSQL de test requis
OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:…@localhost:5432/compta_test pytest ocr-worker/tests
# Dans l'image, avec les vrais modèles (CI) : inclut le test d'OCR réel
docker build -f docker/ocr-worker.Dockerfile --target test -t ocr-worker:test . && docker run --rm ocr-worker:test
```

### Embarquer le moteur dans une autre application

Le moteur de lecture (`lire_document` + `extraire`) n'a besoin ni de Celery, ni
de la base, ni du stockage S3 : ceux-ci sont dans l'extra `worker` (installé
par l'image Docker et par `[dev]`). Pour l'utiliser comme bibliothèque :

```bash
pip install paddlepaddle==3.3.1 \
  "ocr-contracts @ git+https://github.com/zieddorbez/OCR_TN@<commit>#subdirectory=packages/ocr_contracts" \
  "ocr-worker @ git+https://github.com/zieddorbez/OCR_TN@<commit>#subdirectory=ocr-worker"
```

```python
from ocr_worker.config import Settings
from ocr_worker.extraction import ContexteExtraction, extraire
from ocr_worker.lecture import lire_document

lecture = lire_document(octets, "application/pdf", Settings())
facture = extraire(lecture.resultat, ContexteExtraction(matricule_societe="1234567APM000")).facture
```

Les boîtes (`Champ.bbox`) sont relatives aux pages **pré-traitées**
(`lecture.pages[i].jpeg`) : afficher ces images-là pour que les surlignages
tombent juste sur les photos redressées.
