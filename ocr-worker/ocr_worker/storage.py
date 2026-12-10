"""Accès au stockage objet du worker (implémentation partagée : `ocr_contracts.stockage`).

Un seul code pour tous les environnements : n'importe quel service compatible
S3 (SeaweedFS en local/auto-hébergé, AWS S3, OVH, Scaleway, Cloudflare R2…).
`LocalStorage` ne sert qu'aux tests unitaires et au développement mono-machine.

Les workers sont SANS ÉTAT : ils lisent l'original depuis le bucket et y
écrivent les images de pages. Aucune donnée ne reste sur le disque du conteneur.

    python -m ocr_worker.storage ensure-bucket   # crée le bucket (init locale)
    python -m ocr_worker.storage selftest        # aller-retour écriture/lecture
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from functools import lru_cache

from ocr_contracts.stockage import (
    ConfigStockage,
    DepotPresigne,
    InfoObjet,
    Stockage,
    StockageLocal,
    StockageS3,
    creer_stockage,
)

from ocr_worker.config import Settings, get_settings

log = logging.getLogger(__name__)

# Noms historiques (livrables 1 à 4).
ObjectStorage = Stockage
S3Storage = StockageS3

__all__ = [
    "ConfigStockage", "DepotPresigne", "InfoObjet", "LocalStorage", "ObjectStorage", "S3Storage",
    "config_stockage", "get_storage",
]


def config_stockage(settings: Settings) -> ConfigStockage:
    return ConfigStockage(
        backend=settings.storage_backend,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
        endpoint_url=settings.s3_endpoint_url,
        public_endpoint_url=settings.s3_public_endpoint_url,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
        addressing_style=settings.s3_addressing_style,
        server_side_encryption=settings.s3_server_side_encryption,
        kms_key_id=settings.s3_kms_key_id,
        local_root=settings.local_storage_root,
    )


def LocalStorage(settings: Settings) -> StockageLocal:  # compatibilité (ancien nom de classe)
    return StockageLocal(config_stockage(settings))


@lru_cache(maxsize=1)
def get_storage() -> Stockage:
    return creer_stockage(config_stockage(get_settings()))


def _selftest(storage: ObjectStorage) -> None:
    prefix = f"_selftest/{uuid.uuid4()}/"
    key = prefix + "probe.txt"
    storage.put_bytes(key, b"millimes:1.000", "text/plain")
    assert storage.exists(key), "objet introuvable après écriture"
    assert storage.get_bytes(key) == b"millimes:1.000", "contenu différent"
    assert storage.delete_prefix(prefix) == 1, "suppression incomplète"
    assert not storage.exists(key), "objet toujours présent après suppression"


def main(argv: list[str] | None = None) -> int:
    from ocr_worker.logging_setup import configure_logging

    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["ensure-bucket", "selftest"])
    args = parser.parse_args(argv)
    configure_logging(get_settings())
    storage = get_storage()
    if args.command == "ensure-bucket":
        if not isinstance(storage, StockageS3):
            print("Stockage local : rien à créer")
            return 0
        storage.ensure_bucket()
    else:
        _selftest(storage)
        print("selftest stockage OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
