FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    TZ=Asia/Ho_Chi_Minh \
    LOCAL_ONNX_RETRIEVAL_ENABLED=true \
    LOCAL_ONNX_STRICT_STARTUP=true \
    LOCAL_ONNX_EXECUTION_PROVIDER=cpu \
    LOCAL_MODEL_MANIFEST_PATH=/app/models/model_manifest.json \
    LOCAL_MODELS_DIR=/opt/ckpa/models \
    LOCAL_EMBEDDING_MODEL_DIR=/opt/ckpa/models/vietnamese-embedding \
    LOCAL_RERANKER_ENABLED=false \
    LOCAL_RERANKER_MODEL_DIR=/opt/ckpa/models/bge-reranker-v2-m3 \
    RETRIEVAL_RERANK_CANDIDATES=25 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir -e ".[prod]"

# Zero model weights baked into image: mount pre-verified host volume at /opt/ckpa/models:ro
COPY . .

RUN groupadd --system appuser \
    && useradd --system --gid appuser --home-dir /app --shell /sbin/nologin appuser \
    && mkdir -p /opt/ckpa/models /var/lib/ckpa/sealed-eval-output \
    && chown -R appuser:appuser /app /opt/ckpa/models /var/lib/ckpa/sealed-eval-output

USER appuser
EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
