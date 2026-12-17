"""Backward-compatible re-export of shared Vietnamese citation UX helpers [CKPA-105]."""

from src.shared.citation_text import (
    CitationExcerptResult,
    ExcerptStatus,
    GuidanceLengthAssessment,
    GuidanceLengthStatus,
    assess_guidance_length,
    count_vietnamese_words,
    extract_citation_excerpt,
    normalize_vietnamese_nfc,
    trim_guidance_at_sentence_boundary,
)

__all__ = [
    "CitationExcerptResult",
    "ExcerptStatus",
    "GuidanceLengthAssessment",
    "GuidanceLengthStatus",
    "assess_guidance_length",
    "count_vietnamese_words",
    "extract_citation_excerpt",
    "normalize_vietnamese_nfc",
    "trim_guidance_at_sentence_boundary",
]
