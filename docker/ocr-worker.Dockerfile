# syntax=docker/dockerfile:1.7
#
# Image du worker OCR (Celery + PaddleOCR + OpenCV + PyMuPDF).
# Contexte de build : la racine `ocr/`.
#
#   docker build -f docker/ocr-worker.Dockerfile -t compta/ocr-worker:dev .
#
# Arguments :
#   MODELS_SOURCE  download (défaut) : télécharge les modèles au build (réseau requis)
#                  local             : copie ./models/paddlex (build hors ligne / CI sans Internet)
#                  none              : aucun modèle (tests d'infra uniquement, l'OCR échouera)
#   PADDLE_SPEC    paquet Paddle à installer (CPU par défaut).
#                  GPU : changer BASE_IMAGE pour une image CUDA + PADDLE_SPEC=paddlepaddle-gpu==…
#                  et PADDLE_INDEX_URL vers l'index Paddle correspondant à la version CUDA.

ARG BASE_IMAGE=python:3.11-slim-bookworm
ARG MODELS_SOURCE=download

# ---------------------------------------------------------------------------
FROM ${BASE_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH
# libgl1/libglib2.0-0 : requis par opencv-contrib-python (tiré par PaddleOCR)
# libgomp1             : OpenMP pour PaddlePaddle CPU
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 libgl1 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 ocr \
 && useradd --uid 10001 --gid ocr --create-home --shell /usr/sbin/nologin ocr

# ---------------------------------------------------------------------------
FROM base AS builder
ARG PADDLE_SPEC="paddlepaddle==3.3.1"
ARG PADDLE_INDEX_URL=""
RUN python -m venv "$VIRTUAL_ENV"
# 1) Paddle d'abord : couche la plus lourde, la plus stable.
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ -n "$PADDLE_INDEX_URL" ]; then \
        pip install "$PADDLE_SPEC" --index-url "$PADDLE_INDEX_URL" --extra-index-url https://pypi.org/simple; \
    else \
        pip install "$PADDLE_SPEC"; \
    fi
# 2) Le reste des dépendances, puis nos paquets.
COPY packages/ocr_contracts /src/packages/ocr_contracts
COPY ocr-worker /src/ocr-worker
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install /src/packages/ocr_contracts "/src/ocr-worker[worker]" \
 && python -c "import cv2, pymupdf, paddle, paddleocr, celery, boto3; print('imports OK', cv2.__version__, paddle.__version__)"

# ---------------------------------------------------------------------------
# Sources de modèles (seule celle choisie par MODELS_SOURCE est construite).
FROM builder AS models-download
ENV PADDLE_PDX_CACHE_HOME=/opt/models/paddlex
RUN python /src/ocr-worker/scripts/download_models.py

FROM base AS models-local
COPY models/paddlex /opt/models/paddlex

FROM base AS models-none
RUN mkdir -p /opt/models/paddlex

FROM models-${MODELS_SOURCE} AS models

# ---------------------------------------------------------------------------
FROM base AS runtime
LABEL org.opencontainers.image.title="ocr-worker" \
      org.opencontainers.image.description="Worker OCR factures fournisseurs (Tunisie)"
COPY --from=builder /opt/venv /opt/venv
COPY --from=models --chown=ocr:ocr /opt/models/paddlex /opt/models/paddlex
ENV OCR_MODELS_DIR=/opt/models/paddlex \
    PADDLE_PDX_CACHE_HOME=/opt/models/paddlex \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    OCR_RUN_DIR=/tmp/ocr-worker \
    HOME=/home/ocr
USER ocr
WORKDIR /home/ocr
# Docker / Compose. En Kubernetes, déclarer des sondes exec équivalentes.
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD ["python", "-m", "ocr_worker.healthcheck", "--readiness"]
# SIGTERM = arrêt « à chaud » de Celery : plus de nouvelles tâches, les tâches
# en cours se terminent (prévoir un délai de grâce >= OCR_TASK_TIME_LIMIT).
STOPSIGNAL SIGTERM
CMD ["celery", "--app", "ocr_worker.celery_app", "worker", \
     "--queues", "ocr", "--loglevel", "INFO", \
     "--without-gossip", "--without-mingle", "--without-heartbeat"]

# ---------------------------------------------------------------------------
# Étape de test (CI) : image finale + pytest + tests, avec les vrais modèles.
#   docker build -f docker/ocr-worker.Dockerfile --target test -t ocr-worker:test . \
#     && docker run --rm ocr-worker:test
FROM runtime AS test
USER root
RUN --mount=type=cache,target=/root/.cache/pip pip install "pytest>=8"
COPY --chown=ocr:ocr ocr-worker/tests /home/ocr/tests
USER ocr
ENV OCR_PRECHARGER_MODELES=false
CMD ["python", "-m", "pytest", "-q", "/home/ocr/tests"]
