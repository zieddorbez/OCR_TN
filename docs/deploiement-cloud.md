# Module OCR : déploiement local, auto-hébergé ou cloud

La même image `ocr-worker` tourne partout. Seules les variables `OCR_*` changent.

## 1. Principes qui rendent le module « cloud-ready »

| Principe | Mise en œuvre |
|---|---|
| Workers sans état | Fichiers dans un stockage objet S3, état dans PostgreSQL. Aucun disque persistant sur le worker. |
| Configuration par l'environnement | `ocr_worker/config.py` (pydantic-settings, préfixe `OCR_`), validée au démarrage. En production, Redis sans TLS est refusé, sauf exception explicite. |
| Pas de secret dans l'image | Identifiants S3 optionnels : en cloud, on utilise l'identité IAM du conteneur (rôle de tâche ECS, IRSA, Workload Identity…). |
| Modèles intégrés à l'image | Démarrage rapide pour l'autoscaling, aucun appel à Hugging Face ou Baidu en production, version figée. |
| Arrêt propre | SIGTERM : Celery cesse de prendre des tâches et finit celles en cours. La sonde *readiness* passe KO immédiatement. Délai de grâce : 330 s. |
| Tolérance aux pannes | `acks_late` + `reject_on_worker_lost` : un réplica tué en pleine tâche, la facture est re-traitée. Les tâches sont idempotentes (garde sur le statut en base, étape 4). |
| Logs | JSON sur stdout, collectés par la plateforme. |
| Fichiers lourds hors de l'API | Le navigateur ou le mobile envoie le fichier directement au bucket via une URL pré-signée (étape 5). L'API ne reçoit que des métadonnées. |

## 2. Correspondance des services

| Rôle | Local / auto-hébergé | AWS | Google Cloud | Azure | OVHcloud / Scaleway |
|---|---|---|---|---|---|
| Worker OCR | compose `ocr-worker` | ECS Fargate ou EKS | GKE | AKS / Container Apps | Managed Kubernetes / Serverless Containers* |
| File (Redis) | `redis` (profil `infra`) | ElastiCache (TLS) | Memorystore | Azure Cache for Redis | Managed Redis/Valkey |
| Stockage objet | `seaweedfs` (S3) | S3 | GCS (API XML interop) | Blob via passerelle S3** | Object Storage S3 |
| PostgreSQL | `postgres` | RDS / Aurora | Cloud SQL | Flexible Server | Managed PostgreSQL |
| LLM (optionnel) | `ollama` (profil `llm`) | Nœud GPU (EKS) | Pool GPU GKE | Pool GPU AKS | Instance GPU |

\* Les workers de file ne doivent pas tourner sur une plateforme qui met les conteneurs en pause entre deux requêtes HTTP.
\*\* Azure Blob n'est pas compatible S3 nativement. Si Azure est retenu, il faudra ajouter une implémentation `AzureBlobStorage` derrière l'interface `ObjectStorage` (≈ 80 lignes).

**Remarque sur MinIO :** l'image `minio/minio` n'est plus publiée sur Docker Hub (distribution en source uniquement depuis fin 2025). SeaweedFS (Apache 2.0) la remplace pour le local et l'auto-hébergement. Le code ne dépend que de l'API S3.

## 3. Dimensionnement

- Par conteneur : `concurrency × OCR_CPU_THREADS ≈ vCPU`. Exemple : 4 vCPU → `OCR_WORKER_CONCURRENCY=2`, `OCR_CPU_THREADS=2`.
- Mémoire : compter environ 1,5 à 2 Go par process (modèles fr + ar). Point de départ : 4 vCPU / 6 Go pour 2 process. À affiner avec les mesures de l'étape 3.
- `OCR_TASK_TIME_LIMIT` (300 s) borne une facture. Le délai de grâce de la plateforme doit être supérieur.
- Redis : `maxmemory-policy noeviction`, obligatoire. Une politique d'éviction peut supprimer des messages de la file.

## 4. Kubernetes : esquisse (manifests complets fournis à la demande)

```yaml
# Deployment (extrait)
spec:
  template:
    spec:
      terminationGracePeriodSeconds: 330
      securityContext: { runAsNonRoot: true, runAsUser: 10001, fsGroup: 10001 }
      containers:
        - name: ocr-worker
          image: registry.example.com/compta/ocr-worker:<sha-du-commit>
          args: ["celery","--app","ocr_worker.celery_app","worker","--queues","ocr",
                 "--concurrency","2","--without-gossip","--without-mingle","--without-heartbeat"]
          envFrom: [{ secretRef: { name: ocr-worker-env } }]
          resources:
            requests: { cpu: "3", memory: 5Gi }
            limits:   { cpu: "4", memory: 6Gi }
          startupProbe:   { exec: { command: ["python","-m","ocr_worker.healthcheck","--readiness"] }, periodSeconds: 5, failureThreshold: 36 }
          readinessProbe: { exec: { command: ["python","-m","ocr_worker.healthcheck","--readiness"] }, periodSeconds: 15 }
          livenessProbe:  { exec: { command: ["python","-m","ocr_worker.healthcheck","--liveness"] },  periodSeconds: 30 }
          volumeMounts: [{ name: tmp, mountPath: /tmp }]
      volumes: [{ name: tmp, emptyDir: { medium: Memory, sizeLimit: 512Mi } }]
---
# Autoscaling sur la longueur de la file Celery (liste Redis « ocr ») avec KEDA
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: { name: ocr-worker }
spec:
  scaleTargetRef: { name: ocr-worker }
  minReplicaCount: 1        # 0 possible hors heures ouvrées (démarrage à froid ≈ 30-60 s)
  maxReplicaCount: 10
  triggers:
    - type: redis
      metadata: { listName: ocr, listLength: "4", enableTLS: "true" }
      authenticationRef: { name: redis-auth }
```

## 5. Construire l'image

```bash
# Standard (réseau vers PyPI, Debian et l'hébergeur des modèles Paddle requis)
docker build -f docker/ocr-worker.Dockerfile -t compta/ocr-worker:$(git rev-parse --short HEAD) .

# CI sans Internet : déposer les modèles dans ./models/paddlex puis
docker build -f docker/ocr-worker.Dockerfile --build-arg MODELS_SOURCE=local -t … .
```

Utiliser des tags immuables (SHA du commit) et scanner l'image (Trivy, Grype) dans la CI.

## 6. Ce que l'API principale doit connaître

L'API n'installe que `packages/ocr_contracts` (aucune dépendance lourde) et a besoin de :

- `OCR_BROKER_URL`, pour envoyer les tâches avec `send_task` ;
- les variables `OCR_S3_*`, pour générer les URL pré-signées d'upload et d'affichage ;
- sa propre connexion PostgreSQL (tables du schéma `ocr`, étape 2).

## 7. Données et conformité : points à valider avant la mise en production

- **Localisation des données :** les factures contiennent des données personnelles et fiscales. Un hébergement hors de Tunisie peut être encadré par la loi organique n° 2004-63 (INPDP). Faire valider le choix de la région cloud par votre conseil juridique.
- **Conservation :** les pièces comptables doivent être conservées pendant la durée légale (10 ans en général). Prévoir une règle de cycle de vie du bucket (passage en classe froide, pas de suppression automatique) et la gestion des versions des objets.
- **Chiffrement :** au repos avec `OCR_S3_SERVER_SIDE_ENCRYPTION=AES256` ou `aws:kms`, en transit avec `rediss://` et `sslmode=require`.
- **Isolation par société :** préfixe `societes/<id>/…` dans le bucket, filtrage `societe_id` en base (étape 2).

## API (livrable 5)

- Intégrée à l'API comptable (routeur `ocr_api`), ou déployée seule (`docker/ocr-api.Dockerfile`, image légère sans OCR, utilisateur non-root, système de fichiers en lecture seule possible).
- Les fichiers vont **directement** du navigateur/mobile au bucket (URL présignée, SHA-256 signé) : configurer le **CORS du bucket** et `OCR_S3_PUBLIC_ENDPOINT_URL` (voir `docs/api.md`).
- Sondes : `/sante` (liveness), `/sante/pret` (readiness, teste PostgreSQL).
