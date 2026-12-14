FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    TZ=Asia/Ho_Chi_Minh \
    LOCAL_ONNX_RETRIEVAL_ENABLED=true \
    LOCAL_EMBEDDING_MODEL_DIR=/opt/ckpa/models/multilingual-e5-small \
    LOCAL_RERANKER_ENABLED=true \
    LOCAL_RERANKER_MODEL_DIR=/opt/ckpa/models/mmarco-minilm-reranker \
    RETRIEVAL_RERANK_CANDIDATES=40 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false

COPY worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/models/model_manifest.json /tmp/model_manifest.json
COPY backend/scripts/download_onnx_models.py /tmp/download_onnx_models.py
RUN python /tmp/download_onnx_models.py --output-dir /opt/ckpa/models --manifest /tmp/model_manifest.json \
    && rm -f /tmp/download_onnx_models.py /tmp/model_manifest.json

COPY worker/src ./src

RUN groupadd --system appuser \
    && useradd --system --gid appuser --home-dir /app --shell /sbin/nologin appuser \
    && chown -R appuser:appuser /app /opt/ckpa/models

USER appuser
CMD ["celery", "-A", "src.celery_app", "worker", "-l", "info"]
