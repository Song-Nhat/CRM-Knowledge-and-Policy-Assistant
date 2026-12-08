"""Shared Unicode NFC normalization and contextual passage fingerprinting helpers."""

from __future__ import annotations

import hashlib
import re
import unicodedata

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def normalize_text_nfc(text: str | None) -> str:
    """Normalize text to Unicode NFC while stripping invisible zero-width characters."""
    if not text:
        return ""
    return unicodedata.normalize("NFC", _ZERO_WIDTH_RE.sub("", text))


def build_contextual_passage_text(
    *,
    document_title: str | None = None,
    clause_ref: str | None = None,
    title: str | None = None,
    content: str | None = None,
) -> str:
    """Build deterministic contextual text prepending document/clause/title hierarchy.

    Adapted from RAG-Anything section-path grounding (0 extra LLM calls).
    """
    header_parts = [
        normalize_text_nfc(part).strip()
        for part in (document_title, clause_ref, title)
        if part and normalize_text_nfc(part).strip()
    ]
    body = normalize_text_nfc(content).strip()
    if header_parts and body:
        return f"{' | '.join(header_parts)}\n{body}"
    if header_parts:
        return " | ".join(header_parts)
    return body


def compute_embedding_content_sha256(
    contextual_text: str,
    *,
    embedding_model: str,
    embedding_dim: int,
) -> str:
    """Compute a stable SHA-256 fingerprint binding content, model, and vector dimension."""
    normalized = normalize_text_nfc(contextual_text)
    canonical = f"{embedding_model.strip()}|{int(embedding_dim)}|{normalized}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
