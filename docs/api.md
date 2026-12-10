# API du module OCR (livrable 5)

Paquet `ocr-api` : FastAPI, SQLAlchemy asynchrone (psycopg 3), sans OpenCV ni Paddle. Deux façons de l'utiliser.

**1. Dans l'API comptable (recommandé)** : un seul service, une seule authentification.

```python
from contextlib import asynccontextmanager
from ocr_api import ContexteRequete, contexte_requete, demarrer_ocr, routeur

@asynccontextmanager
async def lifespan(app):
    async with demarrer_ocr(app):          # moteur SQL, stockage S3, envoi Celery
        yield

app = FastAPI(lifespan=lifespan)
app.include_router(routeur, prefix="/ocr/v1")

async def contexte_comptable(user = Depends(utilisateur_courant)) -> ContexteRequete:
    # Société active de l'utilisateur, vérifiée par VOTRE contrôle d'accès.
    return ContexteRequete(societe_id=user.societe_id, utilisateur_id=user.id,
                           societe_matricule=user.societe.matricule_fiscal)

app.dependency_overrides[contexte_requete] = contexte_comptable
```

**2. Service autonome** (`docker/ocr-api.Dockerfile`, profil compose `api`) : pour le développement, ou derrière une passerelle qui authentifie et injecte `X-Societe-Id`. `OCR_AUTH=entetes` est **refusé en production**.

## Endpoints (`/ocr/v1`)

| Méthode | Chemin | Rôle |
|---|---|---|
| POST | `/documents` | Déclare un fichier (nom, type, taille, SHA-256) et renvoie l'URL de dépôt direct |
| POST | `/documents/{id}/depot-termine` | Vérifie la taille et le SHA-256 de l'objet stocké, puis lance l'OCR (202) |
| PUT | `/documents/{id}/fichier` | Variante : dépôt multipart via l'API (stockage sans URL présignée) |
| GET | `/documents` | Liste paginée par curseur, filtres `statut` et `fournisseur_matricule` |
| GET | `/documents/compteurs` | Nombre de documents par statut (badges) |
| GET | `/documents/{id}` | Détail : extraction (valeurs, confiance, bbox), anomalies, URL des pages |
| GET | `/documents/{id}/pages/{n}/image` | Image redressée (redirection 307 vers une URL signée) |
| GET | `/documents/{id}/original` | Fichier d'origine (307) |
| PUT | `/documents/{id}/correction` | Enregistre les valeurs corrigées et renvoie la **revalidation immédiate** |
| POST | `/documents/{id}/valider` | Validation ; `forcer` + `motif` en cas d'anomalie bloquante ; alimente la mémoire fournisseur |
| POST | `/documents/{id}/rouvrir` | VALIDE → A_VERIFIER |
| POST | `/documents/{id}/relancer` | Relance l'OCR (option `use_llm`) ; la correction en cours est abandonnée |
| DELETE | `/documents/{id}` | Supprime un document non validé (une facture VALIDE est conservée, 409) |

La documentation interactive est sur `/docs` (désactivée en production).

## Dépôt d'un fichier (web et Capacitor)

```text
client : sha256 = SHA-256(fichier)                 (Web Crypto : crypto.subtle.digest)
POST /documents {nom_fichier, mime_type, taille_octets, sha256}
  -> 201 {document, depot: {url, entetes, expire_le}}
PUT depot.url  (corps = fichier, en-têtes = depot.entetes, à l'identique)
POST /documents/{id}/depot-termine  -> 202, statut EN_FILE
GET /documents/{id} toutes les 2 s, tant que le statut vaut EN_FILE ou EN_COURS
```

**Intégrité.** L'en-tête `x-amz-checksum-sha256` est **signé** dans l'URL. Le stockage refuse un fichier différent : c'est vérifié avec SeaweedFS, qui répond 400 à un fichier altéré. `depot-termine` revérifie ensuite la taille et la somme ; un fichier non conforme est supprimé (422).

**Le fichier ne transite pas par l'API.** Cela évite des Mo de photos dans les pods de l'API et les limites de taille des répartiteurs de charge cloud.

**Doublons.** Re-déclarer le même SHA-256 renvoie une nouvelle URL si le dépôt avait été abandonné (200, `existant`). Si le fichier est déjà déposé, la réponse est 409 `FICHIER_DEJA_DEPOSE` avec l'identifiant du document existant.

**Panne de la file (Redis).** Le document reste `EN_FILE` et l'API répond 503. Rappeler `depot-termine` renvoie la tâche.

## Concurrence et erreurs

**Verrou optimiste.** Toute modification exige `If-Match: "<version>"`, la valeur reçue dans `ETag` ou `version`.

| Cas | Réponse |
|---|---|
| `If-Match` absent | 428 |
| Version périmée (un autre comptable, ou le worker, est passé entre-temps) | 412 |

Les erreurs ont la forme `{"detail": {"code": "…", "message": "…", …}}` :

| Code | HTTP | Signification |
|---|---|---|
| `DOCUMENT_INCONNU` | 404 | Inexistant **ou d'une autre société**. La réponse ne révèle pas lequel des deux |
| `STATUT_INCOMPATIBLE` | 409 | Action impossible dans l'état courant |
| `FICHIER_DEJA_DEPOSE` | 409 | Même fichier déjà déposé (`document_id` fourni) |
| `FICHIER_ABSENT` | 409 | Dépôt non effectué |
| `FICHIER_TROP_GROS` | 413 | Fichier au-delà de `OCR_TAILLE_MAX_MO` |
| `FICHIER_DIFFERENT` | 422 | Taille ou SHA-256 différents de ceux déclarés |
| `TYPE_INCOHERENT` | 422 | Contenu différent du type déclaré |
| `ANOMALIES_BLOQUANTES` | 422 | Liste des anomalies fournie |
| `MOTIF_REQUIS` | 422 | Forçage de la validation sans motif |
| `CONSERVATION_LEGALE` | 409 | Suppression d'une pièce comptable validée |
| `FILE_INDISPONIBLE` | 503 | Redis injoignable : réessayer |

## Règles métier

**Correction.** La correction revalide avec **les mêmes règles que le worker** (`ocr_contracts.validation`) : paramètres fiscaux à la date de la facture, doublon, matricule de la société. Les règles de confiance ne s'appliquent pas, puisqu'un humain a relu. Le document reste `A_VERIFIER` jusqu'à une validation explicite.

**Validation forcée.** Elle est enregistrée avec le motif (`validation_forcee`, `motif_forcage`, contrainte en base : 5 caractères au moins), l'utilisateur et la date.

**Mémoire fournisseur.** À la validation, on n'apprend que :
- les zones **désignées à la main** ;
- les zones dont la valeur extraite **n'a pas été modifiée**.

Une valeur corrigée sans zone désignée n'apprend rien : l'ancienne zone était fausse.

## Configuration (`OCR_*`, comme le worker)

Mêmes variables que le worker pour la base, le broker et le stockage, plus :

| Variable | Défaut | Rôle |
|---|---|---|
| `OCR_TAILLE_MAX_MO` | 20 | Taille maximale d'un fichier |
| `OCR_DEPOT_EXPIRATION_S` | 900 | Durée de validité des URL de dépôt |
| `OCR_LECTURE_EXPIRATION_S` | 300 | Durée de validité des URL de lecture |
| `OCR_CORS_ORIGINES` | — | Origines autorisées, mode autonome seulement |
| `OCR_AUTH` | `aucune` | `aucune` impose de surcharger `contexte_requete` ; `entetes` est réservé au développement |
| `OCR_DB_POOL_SIZE` | 5 | Taille du pool de connexions |

## CORS du bucket (cloud)

Le navigateur et l'application Capacitor écrivent **directement dans le bucket**. Le bucket doit donc autoriser l'origine de l'application. SeaweedFS l'accepte par défaut ; sur AWS, OVH ou Scaleway, il faut une règle CORS :

```json
{"CORSRules": [{"AllowedOrigins": ["https://compta.example.tn", "capacitor://localhost", "https://localhost"],
                "AllowedMethods": ["PUT", "GET"],
                "AllowedHeaders": ["content-type", "x-amz-checksum-sha256", "x-amz-server-side-encryption"],
                "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3600}]}
```

```bash
aws s3api put-bucket-cors --bucket compta-ocr --cors-configuration file://cors.json   # (+ --endpoint-url hors AWS)
```

`capacitor://localhost` correspond à l'application iOS et `https://localhost` à Android (schéma par défaut de Capacitor). `OCR_S3_PUBLIC_ENDPOINT_URL` doit être l'adresse du stockage **joignable par les téléphones**.
