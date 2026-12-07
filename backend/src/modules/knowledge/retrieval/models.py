"""Retrieval domain structures and re-exported Vietnamese CRM glossary (VN 01, ANS 02)."""

from dataclasses import dataclass

from src.shared.vn_glossary import (
    VIETNAMESE_CRM_SYNONYMS,
    VIETNAMESE_NEGATIONS,
    VIETNAMESE_TECHNICAL_TERMS,
    VIETNAMESE_UNACCENT_MAPPINGS,
)

__all__ = [
    "RetrievalHit",
    "VIETNAMESE_CRM_SYNONYMS",
    "VIETNAMESE_NEGATIONS",
    "VIETNAMESE_TECHNICAL_TERMS",
    "VIETNAMESE_UNACCENT_MAPPINGS",
]


@dataclass(frozen=True, slots=True)
class RetrievalHit:
    """Intermediate hybrid RRF retrieval candidate prior to answer generation."""

    passage_id: str
    score: float
    matched_terms: tuple[str, ...]
