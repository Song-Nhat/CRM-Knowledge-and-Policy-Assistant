"""Vietnamese Unicode NFC, 100-250 word telemetry, and boundary-safe citation helpers [CKPA-105]."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

ExcerptStatus = Literal[
    "in_range",
    "short_source",
    "truncated_at_boundary",
    "single_block_over_limit",
    "empty",
]

GuidanceLengthStatus = Literal["in_range", "below_min", "above_max"]

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?<!\d)(?<!Điều\s)(?<!Khoản\s)(?<!Mục\s)(?<=[.!?…])\s+(?=[\"“'(\[]?[A-ZÀ-Ỹ0-9])"
)
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n+")


@dataclass(frozen=True, slots=True)
class CitationExcerptResult:
    """Result of extracting a sentence/paragraph-bounded verbatim excerpt."""

    raw_excerpt: str
    normalized_excerpt: str
    word_count: int
    status: ExcerptStatus
    total_source_words: int


@dataclass(frozen=True, slots=True)
class GuidanceLengthAssessment:
    """Vietnamese guidance word-count assessment against the 100-250 word target."""

    normalized_text: str
    word_count: int
    status: GuidanceLengthStatus
    min_words: int
    max_words: int


def normalize_vietnamese_nfc(text: str) -> str:
    """Normalize Vietnamese text to Unicode NFC and strip invisible zero-width characters."""
    if not text:
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    return unicodedata.normalize("NFC", cleaned)


def count_vietnamese_words(text: str) -> int:
    """Count whitespace-delimited Vietnamese words after Unicode NFC normalization."""
    normalized = normalize_vietnamese_nfc(text)
    if not normalized.strip():
        return 0
    return len(normalized.split())


def assess_guidance_length(
    text: str,
    *,
    min_words: int = 100,
    max_words: int = 250,
) -> GuidanceLengthAssessment:
    """Assess whether Vietnamese guidance fits within [min_words, max_words]."""
    normalized = normalize_vietnamese_nfc(text).strip()
    wc = count_vietnamese_words(normalized)
    if wc < min_words:
        status: GuidanceLengthStatus = "below_min"
    elif wc > max_words:
        status = "above_max"
    else:
        status = "in_range"
    return GuidanceLengthAssessment(
        normalized_text=normalized,
        word_count=wc,
        status=status,
        min_words=min_words,
        max_words=max_words,
    )


def _is_structured_block(block_text: str) -> bool:
    """Detect markdown tables or bullet/numbered lists that must stay intact."""
    lines = [ln.strip() for ln in block_text.splitlines() if ln.strip()]
    if not lines:
        return False
    table_lines = sum(1 for ln in lines if ln.startswith("|") and "|" in ln[1:])
    if table_lines >= 2:
        return True
    list_lines = sum(1 for ln in lines if re.match(r"^(?:[-*•]|\d+[.)])\s+", ln))
    return list_lines >= 2 and list_lines == len(lines)


def _iter_unit_spans(text: str) -> list[tuple[int, int]]:
    """Return verbatim (start, end) character spans along paragraph/sentence boundaries."""
    spans: list[tuple[int, int]] = []
    pos = 0
    length = len(text)

    for sep in _PARAGRAPH_SPLIT_RE.finditer(text):
        block_start, block_end = pos, sep.start()
        _append_block_spans(text, block_start, block_end, spans)
        pos = sep.end()

    if pos < length:
        _append_block_spans(text, pos, length, spans)
    return spans


def _append_block_spans(
    text: str,
    block_start: int,
    block_end: int,
    out: list[tuple[int, int]],
) -> None:
    raw_block = text[block_start:block_end]
    stripped = raw_block.strip()
    if not stripped:
        return

    leading = len(raw_block) - len(raw_block.lstrip())
    trailing = len(raw_block) - len(raw_block.rstrip())
    clean_start = block_start + leading
    clean_end = block_end - trailing

    if _is_structured_block(text[clean_start:clean_end]):
        out.append((clean_start, clean_end))
        return

    sub = text[clean_start:clean_end]
    last = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(sub):
        part_end = match.start()
        if sub[last:part_end].strip():
            out.append((clean_start + last, clean_start + part_end))
        last = match.end()
    if sub[last:].strip():
        out.append((clean_start + last, clean_end))


def extract_citation_excerpt(
    passage_content: str,
    *,
    min_words: int = 100,
    max_words: int = 250,
) -> CitationExcerptResult:
    """Extract a verbatim excerpt from passage_content strictly on sentence/paragraph boundaries.

    Guarantees:
    - `raw_excerpt in passage_content` is True whenever passage_content is non-empty.
    - Never cuts mid-sentence or mid-table; preserves numbers, negations, and policy terms.
    - Never fabricates text when the source passage has fewer than `min_words` words.
    """
    if min_words < 1 or max_words < min_words:
        raise ValueError("min_words must be >= 1 and max_words >= min_words.")

    stripped = passage_content.strip()
    if not stripped:
        return CitationExcerptResult(
            raw_excerpt="",
            normalized_excerpt="",
            word_count=0,
            status="empty",
            total_source_words=0,
        )

    total_words = count_vietnamese_words(stripped)
    normalized_full = normalize_vietnamese_nfc(stripped)

    if total_words < min_words:
        return CitationExcerptResult(
            raw_excerpt=stripped,
            normalized_excerpt=normalized_full,
            word_count=total_words,
            status="short_source",
            total_source_words=total_words,
        )

    if total_words <= max_words:
        return CitationExcerptResult(
            raw_excerpt=stripped,
            normalized_excerpt=normalized_full,
            word_count=total_words,
            status="in_range",
            total_source_words=total_words,
        )

    spans = _iter_unit_spans(passage_content)
    if not spans:
        return CitationExcerptResult(
            raw_excerpt=stripped,
            normalized_excerpt=normalized_full,
            word_count=total_words,
            status="single_block_over_limit",
            total_source_words=total_words,
        )

    first_start = spans[0][0]
    best_end: int | None = None
    best_words = 0

    for _, end_idx in spans:
        candidate = passage_content[first_start:end_idx].strip()
        wc = count_vietnamese_words(candidate)
        if wc <= max_words:
            best_end = end_idx
            best_words = wc
        else:
            break

    if best_end is None:
        # First indivisible sentence/table/list exceeds max_words: preserve it intact.
        first_excerpt = passage_content[first_start : spans[0][1]].strip()
        return CitationExcerptResult(
            raw_excerpt=first_excerpt,
            normalized_excerpt=normalize_vietnamese_nfc(first_excerpt),
            word_count=count_vietnamese_words(first_excerpt),
            status="single_block_over_limit",
            total_source_words=total_words,
        )

    final_raw = passage_content[first_start:best_end].strip()
    return CitationExcerptResult(
        raw_excerpt=final_raw,
        normalized_excerpt=normalize_vietnamese_nfc(final_raw),
        word_count=best_words,
        status="truncated_at_boundary",
        total_source_words=total_words,
    )


def trim_guidance_at_sentence_boundary(
    guidance_text: str,
    *,
    min_words: int = 100,
    max_words: int = 250,
    protected_tokens: tuple[str, ...] = (),
) -> tuple[str, bool]:
    """Trim long guidance at sentence boundaries only if protected tokens remain intact."""
    normalized = normalize_vietnamese_nfc(guidance_text).strip()
    if count_vietnamese_words(normalized) <= max_words:
        return normalized, False

    spans = _iter_unit_spans(normalized)
    if not spans:
        return normalized, False

    first_start = spans[0][0]
    best_candidate: str | None = None

    for _, end_idx in spans:
        candidate = normalized[first_start:end_idx].strip()
        wc = count_vietnamese_words(candidate)
        if wc > max_words:
            break
        if wc >= min_words or best_candidate is None:
            best_candidate = candidate

    if not best_candidate or count_vietnamese_words(best_candidate) > max_words:
        return normalized, False

    lowered_candidate = re.sub(r"[.,_\s]", "", best_candidate.lower())
    for token in protected_tokens:
        norm_tok = re.sub(r"[.,_\s]", "", normalize_vietnamese_nfc(token).lower())
        if not norm_tok:
            continue
        if any(ch.isdigit() for ch in norm_tok):
            if not re.search(rf"(?<!\d){re.escape(norm_tok)}(?!\d)", lowered_candidate):
                return normalized, False
        elif norm_tok not in lowered_candidate:
            return normalized, False

    return best_candidate, True
