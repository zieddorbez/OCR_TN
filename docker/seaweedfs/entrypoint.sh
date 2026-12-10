#!/bin/sh
# SeaweedFS (stockage objet compatible S3) pour le développement et
# l'auto-hébergement. Les identifiants S3 sont générés depuis l'environnement :
# aucun secret n'est versionné.
set -eu
: "${S3_ACCESS_KEY:?S3_ACCESS_KEY manquant}"
: "${S3_SECRET_KEY:?S3_SECRET_KEY manquant}"
umask 077
cat > /tmp/s3.json <<JSON
{
  "identities": [
    {
      "name": "ocr",
      "credentials": [{ "accessKey": "${S3_ACCESS_KEY}", "secretKey": "${S3_SECRET_KEY}" }],
      "actions": ["Read", "Write", "List", "Tagging", "Admin"]
    }
  ]
}
JSON
exec weed server -dir=/data -ip.bind=0.0.0.0 -master.volumeSizeLimitMB=1024 \
  -volume.max=0 -s3 -s3.port=8333 -s3.config=/tmp/s3.json
