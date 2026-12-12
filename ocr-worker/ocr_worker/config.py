"""Configuration 12-factor : tout passe par des variables d'environnement `OCR_*`.

Le même conteneur tourne en local (Redis/SeaweedFS/Postgres en conteneurs) et
dans le cloud (Redis managé en TLS, stockage objet du fournisseur, Postgres
managé) : seule la configuration change, jamais l'image.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OCR_", extra="ignore", frozen=True)

    environment: Literal["local", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True

    # --- File d'attente -------------------------------------------------------
    # redis://  en local ; rediss:// (TLS) pour un Redis managé.
    broker_url: str = "redis://redis:6379/0"
    allow_insecure_broker: bool = False

    # --- Base de données ------------------------------------------------------
    # Le worker est synchrone (Celery) : driver psycopg 3.
    # En cloud, ajouter `?sslmode=require` (ou verify-full + sslrootcert).
    database_url: SecretStr = SecretStr("postgresql+psycopg://compta:compta@postgres:5432/compta")
    database_pool_size: int = Field(default=2, ge=1, le=20)

    # --- Stockage objet -------------------------------------------------------
    storage_backend: Literal["s3", "local"] = "s3"
    s3_bucket: str = "compta-ocr"
    s3_region: str = "us-east-1"
    # None => AWS S3 natif. Sinon URL du service compatible S3
    # (SeaweedFS local, OVH, Scaleway, Cloudflare R2, GCS interop…).
    s3_endpoint_url: str | None = None
    # URL vue par le navigateur pour les URL pré-signées (en local, l'endpoint
    # interne `http://seaweedfs:8333` n'est pas joignable depuis le navigateur).
    s3_public_endpoint_url: str | None = None
    # None => chaîne d'identifiants par défaut de boto3 (rôle IAM, IRSA,
    # Workload Identity…) : à privilégier en cloud, aucune clé dans l'env.
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_addressing_style: Literal["auto", "path", "virtual"] = "auto"
    s3_server_side_encryption: Literal["none", "AES256", "aws:kms"] = "none"
    s3_kms_key_id: str | None = None
    local_storage_root: Path = Path("/data/ocr")

    # --- Calcul ---------------------------------------------------------------
    # Threads par process worker. Règle : concurrency × cpu_threads ≈ nb vCPU.
    cpu_threads: int = Field(default=2, ge=1, le=32)
    task_soft_time_limit: int = Field(default=240, ge=30)
    task_time_limit: int = Field(default=300, ge=60)
    # PaddlePaddle fuit un peu de mémoire : on recycle les process.
    max_tasks_per_child: int = Field(default=50, ge=1)
    max_memory_per_child_kb: int = Field(default=3_000_000, ge=500_000)

    # --- Lecture / pré-traitement ---------------------------------------------
    max_pages: int = Field(default=20, ge=1, le=200)
    render_dpi: int = Field(default=300, ge=150, le=600)
    # Plus grand côté d'une photo après redimensionnement (A4 à 300 DPI ≈ 3508 px).
    max_cote_px: int = Field(default=3508, ge=1000, le=8000)
    max_pixels_image: int = Field(default=60_000_000, ge=1_000_000)
    # En dessous de ce score latin, on retente la ligne avec le modèle arabe.
    seuil_essai_arabe: float = Field(default=0.80, ge=0, le=1)
    # Un PDF dont une image couvre plus que cette fraction de page est traité
    # comme un scan, même s'il contient une couche texte (OCR du scanner).
    seuil_couverture_scan: float = Field(default=0.85, ge=0.5, le=1)

    # Plus grand côté de l'image donnée au DÉTECTEUR de texte (vitesse CPU vs
    # petits caractères). À ajuster sur un échantillon de vraies factures.
    det_limit_side_len: int = Field(default=2560, ge=960, le=4096)
    # oneDNN (MKL-DNN) : accélère PaddleOCR sur CPU, mais paddlepaddle 3.3 plante
    # avec sur certains processeurs. Désactivé par défaut ; OCR_MKLDNN=true pour
    # le réactiver là où il a été vérifié.
    mkldnn: bool = False

    # --- Modèles --------------------------------------------------------------
    # False : le worker démarre sans charger PaddleOCR (tests d'infra, image
    # construite avec MODELS_SOURCE=none).
    precharger_modeles: bool = True
    models_dir: Path = Path("/opt/models/paddlex")
    ocr_languages: tuple[str, ...] = ("fr", "ar")

    # --- LLM local (optionnel) ------------------------------------------------
    llm_enabled: bool = False
    ollama_base_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    ollama_timeout_s: float = 120.0

    # --- Sondes ---------------------------------------------------------------
    run_dir: Path = Path("/tmp/ocr-worker")
    heartbeat_interval_s: float = 10.0
    heartbeat_max_age_s: float = 60.0

    @field_validator("broker_url")
    @classmethod
    def _check_broker(cls, v: str) -> str:
        if not v.startswith(("redis://", "rediss://")):
            raise ValueError("OCR_BROKER_URL doit commencer par redis:// ou rediss://")
        return v

    @model_validator(mode="after")
    def _check_coherence(self) -> Settings:
        if self.task_soft_time_limit >= self.task_time_limit:
            raise ValueError("OCR_TASK_SOFT_TIME_LIMIT doit être < OCR_TASK_TIME_LIMIT")
        if (self.s3_access_key_id is None) != (self.s3_secret_access_key is None):
            raise ValueError("Fournir les deux clés S3, ou aucune (identité IAM)")
        if self.environment == "production":
            if self.broker_url.startswith("redis://") and not self.allow_insecure_broker:
                raise ValueError(
                    "En production, utiliser rediss:// (TLS) ou poser "
                    "OCR_ALLOW_INSECURE_BROKER=true si Redis est sur un réseau privé isolé"
                )
            if self.storage_backend != "s3":
                raise ValueError("En production, le stockage doit être S3 (workers sans état)")
        return self

    @property
    def heartbeat_file(self) -> Path:
        return self.run_dir / "heartbeat"

    @property
    def ready_file(self) -> Path:
        return self.run_dir / "ready"

    @property
    def visibility_timeout_s(self) -> int:
        # Avec acks_late, Redis re-livre une tâche non acquittée après ce délai.
        # Il DOIT dépasser largement la durée max d'une tâche, sinon doublons.
        return max(3600, self.task_time_limit * 4)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
