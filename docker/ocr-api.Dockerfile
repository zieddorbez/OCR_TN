# syntax=docker/dockerfile:1.7
#
# Image de l'API OCR autonome (FastAPI + uvicorn), légère : ni OpenCV ni Paddle.
# En intégration, l'API comptable installe plutôt `ocr-api` et monte le routeur.
# Contexte de build : la racine `ocr/`.
#
#   docker build -f docker/ocr-api.Dockerfile -t compta/ocr-api:dev .

ARG BASE_IMAGE=python:3.11-slim-bookworm

FROM ${BASE_IMAGE} AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN python -m venv "$VIRTUAL_ENV"
COPY packages/ocr_contracts /src/packages/ocr_contracts
COPY ocr-api /src/ocr-api
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install "/src/packages/ocr_contracts[db,s3,migrations]" "/src/ocr-api[serveur]" \
 && python -c "import ocr_api.app, uvicorn; print('imports OK')"

FROM ${BASE_IMAGE} AS runtime
LABEL org.opencontainers.image.title="ocr-api" \
      org.opencontainers.image.description="API du module OCR factures fournisseurs (Tunisie)"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN groupadd --gid 10001 ocr && useradd --uid 10001 --gid ocr --create-home --shell /usr/sbin/nologin ocr
COPY --from=builder /opt/venv /opt/venv
USER ocr
WORKDIR /home/ocr
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/sante', timeout=2).status == 200 else 1)"]
# Derrière un reverse proxy / load balancer : en-têtes X-Forwarded-* acceptés.
CMD ["uvicorn", "ocr_api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
