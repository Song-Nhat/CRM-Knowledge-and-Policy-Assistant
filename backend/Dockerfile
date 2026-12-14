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

COPY pyproject.toml .
RUN pip install --no-cache-dir -e ".[prod]"

COPY models/model_manifest.json ./models/model_manifest.json
COPY scripts/download_onnx_models.py ./scripts/download_onnx_models.py
RUN python scripts/download_onnx_models.py --output-dir /opt/ckpa/models --manifest models/model_manifest.json

COPY . .

RUN groupadd --system appuser \
    && useradd --system --gid appuser --home-dir /app --shell /sbin/nologin appuser \
    && chown -R appuser:appuser /app /opt/ckpa/models

USER appuser
EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
