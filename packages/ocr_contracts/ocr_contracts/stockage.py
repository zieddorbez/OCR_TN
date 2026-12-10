"""Stockage objet partagé par l'API et le worker (extra `[s3]` : boto3).

Un seul code pour tous les environnements : n'importe quel service compatible
S3 (SeaweedFS en auto-hébergé, AWS S3, OVH, Scaleway, Cloudflare R2…).
`StockageLocal` ne sert qu'aux tests et au développement mono-machine.

Appels réseau SYNCHRONES (boto3) : côté FastAPI, les appeler via
`anyio.to_thread.run_sync` / `run_in_threadpool`. La signature d'URL est un
simple calcul local et peut rester dans la boucle.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

log = logging.getLogger(__name__)


class ConfigStockage(BaseModel):
    model_config = ConfigDict(frozen=True)

    backend: Literal["s3", "local"] = "s3"
    bucket: str = "compta-ocr"
    region: str = "us-east-1"
    endpoint_url: str | None = None  # None : AWS
    public_endpoint_url: str | None = None  # hôte vu par le navigateur / mobile
    access_key_id: SecretStr | None = None  # None : rôle IAM / identité de charge
    secret_access_key: SecretStr | None = None
    addressing_style: Literal["auto", "path", "virtual"] = "auto"
    server_side_encryption: Literal["none", "AES256", "aws:kms"] = "none"
    kms_key_id: str | None = None
    local_root: Path = Path("/data/ocr")


@dataclass(frozen=True, slots=True)
class DepotPresigne:
    """Ce que le client doit envoyer : PUT `url` avec EXACTEMENT ces en-têtes."""

    url: str
    methode: str = "PUT"
    entetes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class InfoObjet:
    taille: int
    sha256_b64: str | None  # somme vérifiée par le stockage, si disponible
    content_type: str | None


def sha256_hex_vers_b64(sha256_hex: str) -> str:
    return base64.b64encode(bytes.fromhex(sha256_hex)).decode()


class Stockage(Protocol):
    def get_bytes(self, key: str) -> bytes: ...
    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def info(self, key: str) -> InfoObjet | None: ...
    def delete_prefix(self, prefix: str) -> int: ...
    def presigned_get_url(self, key: str, expires_s: int = 300) -> str: ...
    def presigned_put_url(self, key: str, content_type: str, expires_s: int = 300) -> str: ...
    def presigner_depot(
        self, key: str, content_type: str, sha256_hex: str | None, expires_s: int = 600
    ) -> DepotPresigne: ...


def _code_absent(exc: Exception) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code")
    return code in ("404", "NoSuchKey", "NotFound")


class StockageS3:
    def __init__(self, cfg: ConfigStockage) -> None:
        import boto3
        from botocore.config import Config

        self._cfg = cfg
        self._bucket = cfg.bucket
        bcfg = Config(
            signature_version="s3v4",
            s3={"addressing_style": cfg.addressing_style},
            retries={"mode": "adaptive", "max_attempts": 5},
            connect_timeout=5,
            read_timeout=60,
            # Ne calcule/exige une somme que si on la demande (compatibilité
            # SeaweedFS / MinIO / fournisseurs S3 « compatibles »).
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        creds: dict[str, str] = {}
        if cfg.access_key_id and cfg.secret_access_key:
            creds = {
                "aws_access_key_id": cfg.access_key_id.get_secret_value(),
                "aws_secret_access_key": cfg.secret_access_key.get_secret_value(),
            }
        session = boto3.session.Session()
        self._client = session.client(
            "s3", endpoint_url=cfg.endpoint_url, region_name=cfg.region, config=bcfg, **creds
        )
        # Client distinct pour signer des URL avec l'hôte public (navigateur).
        public = cfg.public_endpoint_url or cfg.endpoint_url
        self._presign_client = (
            self._client
            if public == cfg.endpoint_url
            else session.client("s3", endpoint_url=public, region_name=cfg.region, config=bcfg, **creds)
        )

    def _sse_args(self) -> dict[str, str]:
        if self._cfg.server_side_encryption == "none":
            return {}
        args = {"ServerSideEncryption": self._cfg.server_side_encryption}
        if self._cfg.server_side_encryption == "aws:kms" and self._cfg.kms_key_id:
            args["SSEKMSKeyId"] = self._cfg.kms_key_id
        return args

    def get_bytes(self, key: str) -> bytes:
        return self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._bucket, Key=key, Body=data, ContentType=content_type, **self._sse_args()
        )

    def exists(self, key: str) -> bool:
        return self.info(key) is not None

    def info(self, key: str) -> InfoObjet | None:
        from botocore.exceptions import ClientError

        try:
            r = self._client.head_object(Bucket=self._bucket, Key=key, ChecksumMode="ENABLED")
        except ClientError as exc:
            if _code_absent(exc):
                return None
            raise
        return InfoObjet(
            taille=int(r["ContentLength"]),
            sha256_b64=r.get("ChecksumSHA256"),
            content_type=r.get("ContentType"),
        )

    def delete_prefix(self, prefix: str) -> int:
        if not prefix or not prefix.endswith("/"):
            raise ValueError("Le préfixe doit être non vide et se terminer par '/'")
        deleted = 0
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            objets = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objets:
                self._client.delete_objects(Bucket=self._bucket, Delete={"Objects": objets})
                deleted += len(objets)
        return deleted

    def presigned_get_url(self, key: str, expires_s: int = 300) -> str:
        return self._presign_client.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=expires_s
        )

    def presigned_put_url(self, key: str, content_type: str, expires_s: int = 300) -> str:
        return self.presigner_depot(key, content_type, None, expires_s).url

    def presigner_depot(
        self, key: str, content_type: str, sha256_hex: str | None, expires_s: int = 600
    ) -> DepotPresigne:
        """URL de dépôt direct navigateur/mobile -> bucket.

        Avec `sha256_hex`, l'en-tête `x-amz-checksum-sha256` est SIGNÉ : un
        client qui envoie un autre fichier obtient un refus (AWS vérifie la
        somme). Les stockages qui ignorent cet en-tête sont couverts par la
        vérification faite à la confirmation du dépôt.
        """
        params: dict[str, Any] = {
            "Bucket": self._bucket, "Key": key, "ContentType": content_type, **self._sse_args()
        }
        entetes = {"Content-Type": content_type}
        if sha256_hex:
            b64 = sha256_hex_vers_b64(sha256_hex)
            params["ChecksumSHA256"] = b64
            entetes["x-amz-checksum-sha256"] = b64
        if "ServerSideEncryption" in params:
            entetes["x-amz-server-side-encryption"] = params["ServerSideEncryption"]
        if "SSEKMSKeyId" in params:
            entetes["x-amz-server-side-encryption-aws-kms-key-id"] = params["SSEKMSKeyId"]
        url = self._presign_client.generate_presigned_url("put_object", Params=params, ExpiresIn=expires_s)
        return DepotPresigne(url=url, entetes=entetes)

    def ensure_bucket(self) -> None:
        from botocore.exceptions import ClientError

        try:
            self._client.head_bucket(Bucket=self._bucket)
            log.info("bucket déjà présent", extra={"bucket": self._bucket})
        except ClientError:
            self._client.create_bucket(Bucket=self._bucket)
            log.info("bucket créé", extra={"bucket": self._bucket})


class StockageLocal:
    """Stockage disque : tests et développement mono-machine uniquement."""

    def __init__(self, cfg: ConfigStockage) -> None:
        self._root = cfg.local_root.resolve()

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError(f"Clé hors du stockage : {key!r}")
        return path

    def get_bytes(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def info(self, key: str) -> InfoObjet | None:
        path = self._path(key)
        if not path.is_file():
            return None
        data = path.read_bytes()
        return InfoObjet(len(data), base64.b64encode(hashlib.sha256(data).digest()).decode(), None)

    def delete_prefix(self, prefix: str) -> int:
        base = self._path(prefix)
        files = [p for p in base.rglob("*") if p.is_file()] if base.exists() else []
        for p in files:
            p.unlink()
        return len(files)

    def presigned_get_url(self, key: str, expires_s: int = 300) -> str:
        raise NotImplementedError("Stockage local : l'API doit servir le fichier elle-même")

    def presigned_put_url(self, key: str, content_type: str, expires_s: int = 300) -> str:
        raise NotImplementedError("Stockage local : le dépôt passe par l'API")

    def presigner_depot(
        self, key: str, content_type: str, sha256_hex: str | None, expires_s: int = 600
    ) -> DepotPresigne:
        raise NotImplementedError("Stockage local : le dépôt passe par l'API")


def creer_stockage(cfg: ConfigStockage) -> Stockage:
    return StockageS3(cfg) if cfg.backend == "s3" else StockageLocal(cfg)
