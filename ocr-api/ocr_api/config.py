"""Configuration de l'API OCR (variables `OCR_*`, comme le worker).

Les noms de stockage et de broker sont IDENTIQUES à ceux du worker : un même
fichier d'environnement / secret Kubernetes sert aux deux.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from ocr_contracts.stockage import ConfigStockage
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsAPI(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OCR_", frozen=True, extra="ignore")

    environment: Literal["local", "staging", "production"] = "local"

    # PostgreSQL : driver psycopg 3, utilisé en mode asynchrone.
    database_url: SecretStr = SecretStr("postgresql+psycopg://compta:compta@postgres:5432/compta")
    db_pool_size: int = Field(default=5, ge=1)

    broker_url: str = "redis://redis:6379/0"
    allow_insecure_broker: bool = False

    storage_backend: Literal["s3", "local"] = "s3"
    s3_bucket: str = "compta-ocr"
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = None
    s3_public_endpoint_url: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_addressing_style: Literal["auto", "path", "virtual"] = "auto"
    s3_server_side_encryption: Literal["none", "AES256", "aws:kms"] = "none"
    s3_kms_key_id: str | None = None
    local_storage_root: Path = Path("/data/ocr")

    # Dépôt
    taille_max_mo: int = Field(default=20, ge=1, le=200)
    depot_expiration_s: int = Field(default=900, ge=60, le=3600)
    lecture_expiration_s: int = Field(default=300, ge=30, le=3600)

    # Application autonome (en intégration, l'API comptable gère CORS et auth).
    cors_origines: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "capacitor://localhost", "https://localhost"]
    )
    # « entetes » : X-Societe-Id / X-Utilisateur-Id fournis par un proxy de
    # confiance ou en développement. Refusé en production : l'application
    # comptable doit surcharger la dépendance `contexte_requete`.
    auth: Literal["entetes", "aucune"] = "aucune"

    @model_validator(mode="after")
    def _securite(self) -> SettingsAPI:
        if self.environment == "production":
            if self.auth == "entetes":
                raise ValueError("OCR_AUTH=entetes interdit en production")
            if self.broker_url.startswith("redis://") and not self.allow_insecure_broker:
                raise ValueError("En production, le broker doit être chiffré (rediss://)")
            if self.storage_backend != "s3":
                raise ValueError("En production, le stockage doit être S3")
        return self

    @property
    def taille_max_octets(self) -> int:
        return self.taille_max_mo * 1024 * 1024

    def config_stockage(self) -> ConfigStockage:
        return ConfigStockage(
            backend=self.storage_backend,
            bucket=self.s3_bucket,
            region=self.s3_region,
            endpoint_url=self.s3_endpoint_url,
            public_endpoint_url=self.s3_public_endpoint_url,
            access_key_id=self.s3_access_key_id,
            secret_access_key=self.s3_secret_access_key,
            addressing_style=self.s3_addressing_style,
            server_side_encryption=self.s3_server_side_encryption,
            kms_key_id=self.s3_kms_key_id,
            local_root=self.local_storage_root,
        )


@lru_cache(maxsize=1)
def get_settings() -> SettingsAPI:
    return SettingsAPI()
