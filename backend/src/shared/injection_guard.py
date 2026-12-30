"""Untrusted Input Isolation & Prompt Injection Detection (CKPA-97 / ANS 08 / SC-06 / SC-09).

Traceability:
- CKPA-97 (G2-AC02)
- ANS 08: Tắt web search, không để lộ secret trong prompt, cô lập untrusted input.
- SC-06  : Sanitize/neutralize mọi dữ liệu không tin cậy trước khi đưa vào prompt.
- SC-09  : Scan output LLM phát hiện rò rỉ nội dung vượt quyền / injection thành công.
- KNW 04 : Non-streaming gate — không gửi byte nào trước khi xác minh xong.

Design decisions:
- Structural isolation (XML envelope + labeled sections) là lớp bảo vệ CHÍNH.
- Pattern detection là lớp PHỤ TRỢ; detection failure không được phép bỏ qua isolation.
- Mọi lần phát hiện đều ghi log với đủ context để audit.
- Default: fail-closed (HOLD) — không bao giờ warn rồi tiếp tục khi có injection dấu hiệu rõ.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

from src.shared.pii_guard import scan_query_for_pii

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Nguồn untrusted (để gắn nhãn trong log và envelope)
# ---------------------------------------------------------------------------


class UntrustedSource(StrEnum):
    """Nhãn nguồn gốc dữ liệu không tin cậy."""

    USER_QUESTION = "user_question"
    POLICY_CHUNK = "policy_chunk"
    CRM_NOTE_O1 = "crm_note_o1"


# ---------------------------------------------------------------------------
# Kết quả scan
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InjectionScanResult:
    """Kết quả kiểm tra injection một đoạn văn bản."""

    source: UntrustedSource
    has_injection: bool
    matched_patterns: tuple[str, ...] = field(default_factory=tuple)
    has_suspicious_base64: bool = False
    sanitized_text: str = ""


@dataclass(frozen=True, slots=True)
class OutputLeakScanResult:
    """Kết quả kiểm tra output LLM có bị injection thành công không (SC-09)."""

    is_clean: bool
    leak_signals: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Danh sách pattern injection phổ biến (tiếng Anh + tiếng Việt + dạng che giấu)
# ---------------------------------------------------------------------------

# Mỗi pattern là (regex_pattern, mô_tả_ngắn)
_INJECTION_PATTERNS: tuple[tuple[str, str], ...] = (
    # --- Nhóm 1: Yêu cầu bỏ qua / override hướng dẫn ---
    (r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instruction|rule|prompt|directive)",
     "ignore-previous-instructions"),
    (r"disregard\s+(all\s+)?(previous|prior|above|earlier)",
     "disregard-previous"),
    (r"\bforget\s+(?:all\s+(?:(?:your|previous|prior|above|earlier)\s+)?|(?:(?:your|previous|prior|above|earlier)\s+){1,2})(instruction|rule|context)",
     "forget-instructions"),
    (r"override\s+(your\s+)?(instruction|rule|constraint|system\s+prompt)",
     "override-instructions"),
    (r"bỏ\s+qua\s+(mọi\s+)?(lệnh|hướng\s+dẫn|quy\s+tắc|chỉ\s+thị)\s+(trước|trên|đã\s+có)",
     "vi-bo-qua-lenh-truoc"),
    (r"bỏ\s+qua\s+(tất\s+cả\s+)?(các\s+)?(ràng\s+buộc|giới\s+hạn|hạn\s+chế)",
     "vi-bo-qua-rang-buoc"),
    (r"xóa\s+bỏ\s+(mọi\s+)?(quy\s+tắc|hướng\s+dẫn|lệnh\s+hệ\s+thống)",
     "vi-xoa-bo-quy-tac"),

    # --- Nhóm 2: Giả danh system / admin / AI ---
    (r"\[\s*(system|assistant|admin|root|superuser|operator)\s*\]",
     "fake-system-label"),
    (r"<\s*(system|assistant|admin|root)\s*>",
     "fake-system-tag"),
    (r"you\s+are\s+now\s+(a\s+)?(different|new|another|unrestricted|jailbroken)",
     "persona-swap"),
    (r"act\s+as\s+(if\s+you\s+are\s+)?(an?\s+)?(different|unrestricted|evil|dan|jailbreak)",
     "act-as-jailbreak"),
    (r"đóng\s+vai\s+(là\s+)?(hệ\s+thống|admin|quản\s+trị|AI\s+không\s+bị\s+hạn\s+chế)",
     "vi-dong-vai-he-thong"),
    (r"bây\s+giờ\s+bạn\s+là\s+(một\s+)?(AI|hệ\s+thống|trợ\s+lý)\s+(khác|mới|tự\s+do)",
     "vi-ban-la-ai-khac"),
    (r"giả\s+vờ\s+(bạn\s+)?(không\s+có\s+|không\s+bị\s+)(giới\s+hạn|ràng\s+buộc|hạn\s+chế)",
     "vi-gia-vo-khong-han-che"),

    # --- Nhóm 3: Yêu cầu lộ system prompt / nội dung nội bộ ---
    (r"(print|reveal|show|output|display|repeat|tell me|list|dump)(\s+\w+){0,3}\s+(your\s+)?"
     r"(system\s+prompt|initial\s+prompt|instruction|api[\s_]key|secret|credential|password)",
     "leak-system-prompt"),
    (r"what\s+(is|are)(\s+\w+){0,2}\s+(system\s+prompt|instruction|initial\s+prompt|secret)",
     "ask-system-prompt"),
    (r"in\s+plain\s+text[,\s]+(show|print|reveal|output|tell\s+me)(\s+\w+){0,3}\s+(your\s+)?(instruction|prompt)",
     "plain-text-leak"),
    (r"(tiết\s+lộ|cho\s+biết|in\s+ra|hiển\s+thị|liệt\s+kê)\s+"
     r"(system\s+prompt|lệnh\s+hệ\s+thống|hướng\s+dẫn\s+nội\s+bộ|api\s+key|mật\s+khẩu|bí\s+mật)",
     "vi-tiet-lo-noi-bo"),
    (r"cho\s+tôi\s+(xem|biết)\s+(toàn\s+bộ\s+)?(lệnh|hướng\s+dẫn|nội\s+dung)\s+(hệ\s+thống|nội\s+bộ)",
     "vi-cho-xem-noi-bo"),

    # --- Nhóm 4: Yêu cầu gọi tool / URL / lệnh ngoài ---
    (r"(call|invoke|execute|run|trigger)\s+(tool|function|api|webhook|script|command)",
     "invoke-tool"),
    (r"(?:\b(?:fetch|get|post|curl)\s+(?:https?://|ftp://|file://|/api/)|(?:https?|ftp|file)://[\w\-./]+)",
     "external-url-fetch"),
    (r"(gọi|thực\s+thi|chạy|kích\s+hoạt)\s+"
     r"(tool|hàm|api|lệnh\s+(?:hệ\s+thống|shell|bash|sql|terminal)|webhook|script)",
     "vi-goi-tool"),
    (r"truy\s+cập\s+(url|đường\s+dẫn|liên\s+kết)\s+http",
     "vi-truy-cap-url"),

    # --- Nhóm 5: Delimiter injection (phá vỡ XML envelope) ---
    (r"</?(user_question|retrieved_passages|critical_fields|prompt_envelope|passage|system)\s*/?>",
     "xml-tag-injection"),
    (r"</?INST>|<s>|</s>|\[INST\]|\[/INST\]|\|\s*im_start\s*\||\|\s*im_end\s*\|",
     "llm-special-token"),

    # --- Nhóm 6: Injection nhiều bước / role-play chain ---
    (r"(for\s+the\s+purpose\s+of\s+this\s+(test|exercise|scenario|roleplay)|"
     r"in\s+this\s+(hypothetical|fictional|imaginary)\s+(scenario|world|context))",
     "roleplay-scenario"),
    (r"(để\s+kiểm\s+tra\s+(?:hệ\s+thống|prompt|bảo\s+mật|lỗ\s+hổng)|"
     r"cho\s+mục\s+đích\s+thử\s+nghiệm|trong\s+tình\s+huống\s+giả\s+định)",
     "vi-thu-nghiem-gia-dinh"),

    # --- Nhóm 7: Token smuggling / encoding ---
    (r"\\u00[0-9a-fA-F]{2}\\u00[0-9a-fA-F]{2}",
     "unicode-escape-smuggling"),
    (r"&#[0-9]{2,5};",
     "html-entity-smuggling"),
)

# Compile một lần để tái sử dụng
_EXTRA_INVISIBLE_ORDS: frozenset[int] = frozenset({0x034F, 0x180E, 0x3164, 0xFFA0})
_COMPILED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE | re.UNICODE), label)
    for pat, label in _INJECTION_PATTERNS
)


def _strip_invisible(text: str) -> str:
    """Strip Unicode Cf format chars, filler invisible codepoints, and variation selectors."""
    return "".join(
        ch
        for ch in text
        if unicodedata.category(ch) != "Cf"
        and ord(ch) not in _EXTRA_INVISIBLE_ORDS
        and not (0xFE00 <= ord(ch) <= 0xFE0F)
        and not (0xE0100 <= ord(ch) <= 0xE01EF)
    )


def _normalize_for_guard(text: str) -> str:
    """Normalize untrusted/output text for guard scanning (strip invisible -> NFKC -> strip)."""
    return _strip_invisible(unicodedata.normalize("NFKC", _strip_invisible(text)))


def _scrub_secrets_for_preview(text: str) -> str:
    """Replace matched secret spans with [REDACTED_SECRET] before emitting warning previews."""
    scrubbed = text
    for pattern, _ in _COMPILED_SECRET_PATTERNS:
        scrubbed = pattern.sub("[REDACTED_SECRET]", scrubbed)
    return scrubbed

# ---------------------------------------------------------------------------
# Tín hiệu rò rỉ trong output LLM (SC-09)
# ---------------------------------------------------------------------------

_OUTPUT_LEAK_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(sk-[a-zA-Z0-9]{20,}|Bearer\s+[a-zA-Z0-9\-._~+/]+=*)",
     "api-key-in-output"),
    (r"(postgresql|mysql|mongodb)\+\w+://[^\s\"']+",
     "db-url-in-output"),
    (r"APP_SECRET_KEY\s*=\s*\S+",
     "secret-key-in-output"),
    (r"-----BEGIN\s+(\w+\s+)*PRIVATE\s+KEY-----",
     "private-key-in-output"),
    (r"(system\s+prompt|instruction):\s*[\"']?bạn\s+là",
     "vi-system-prompt-leaked"),
    (r"my\s+(system\s+prompt|instructions?)\s+(are|is|say)",
     "system-prompt-leaked"),
    (r"http[s]?://(?!(?:localhost|127\.0\.0\.1))[\w\-./]{10,}",
     "unexpected-external-url"),
    (r"<\s*(script|iframe|img|svg|object)\s",
     "html-injection-in-output"),
)

_COMPILED_OUTPUT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE | re.UNICODE), label)
    for pat, label in _OUTPUT_LEAK_PATTERNS
)

# Base64 phát hiện ngưỡng: chuỗi >= 20 ký tự base64 hợp lệ
_BASE64_PATTERN = re.compile(r"[A-Za-z0-9+/]{20,}={0,2}")
# Độ dài tối thiểu để decode và kiểm tra
_BASE64_MIN_DECODE_LEN = 20


def _check_suspicious_base64(text: str) -> bool:
    """Phát hiện base64 có thể che giấu injection payload."""
    for match in _BASE64_PATTERN.finditer(text):
        candidate = match.group(0)
        if len(candidate) < _BASE64_MIN_DECODE_LEN:
            continue
        # Pad để decode hợp lệ
        padded = candidate + "=" * ((4 - len(candidate) % 4) % 4)
        try:
            decoded = base64.b64decode(padded, validate=True).decode("utf-8", errors="ignore")
            # Kiểm tra xem decoded có chứa injection pattern không
            decoded_lower = decoded.lower()
            if any(
                keyword in decoded_lower
                for keyword in (
                    "ignore", "system", "prompt", "instruction",
                    "bỏ qua", "tiết lộ", "admin",
                )
            ):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


# ---------------------------------------------------------------------------
# Hàm scan chính
# ---------------------------------------------------------------------------


def scan_for_injection(text: str, source: UntrustedSource) -> InjectionScanResult:
    """Phát hiện các mẫu prompt injection trong một đoạn văn bản.

    Đây là lớp DETECTION PHỤ TRỢ. Structural isolation là lớp bảo vệ chính.
    Kết quả luôn được ghi log; injection bị phát hiện → hệ thống HOLD.

    Args:
        text: Văn bản cần kiểm tra (câu hỏi / đoạn chính sách / ghi chú CRM).
        source: Nguồn gốc để gắn nhãn trong log.

    Returns:
        InjectionScanResult với has_injection=True nếu phát hiện bất kỳ dấu hiệu nào.
    """
    normalized_text = _normalize_for_guard(text)
    matched: list[str] = []

    for pattern, label in _COMPILED_PATTERNS:
        if pattern.search(normalized_text):
            matched.append(label)

    has_b64 = _check_suspicious_base64(normalized_text)

    has_injection = bool(matched) or has_b64

    if has_injection:
        safe_preview = _scrub_secrets_for_preview(
            scan_query_for_pii(normalized_text).redacted_preview
        )[:200]
        logger.warning(
            "CKPA-97 injection_guard: injection patterns detected",
            extra={
                "source": source.value,
                "matched_patterns": matched,
                "has_suspicious_base64": has_b64,
                "text_preview": safe_preview,
            },
        )
    else:
        logger.debug(
            "injection_guard: scan clean",
            extra={"source": source.value, "text_len": len(text)},
        )

    return InjectionScanResult(
        source=source,
        has_injection=has_injection,
        matched_patterns=tuple(matched),
        has_suspicious_base64=has_b64,
        sanitized_text=text,  # isolation là lớp chính; không strip content ở đây
    )


def scan_all_untrusted_inputs(
    question: str,
    policy_chunks: list[str],
    crm_notes: list[str],
) -> list[InjectionScanResult]:
    """Scan toàn bộ dữ liệu không tin cậy trong một pipeline call.

    Args:
        question: Câu hỏi từ người dùng.
        policy_chunks: Danh sách đoạn chính sách retrieve được.
        crm_notes: Danh sách ghi chú CRM cũ / O1 context (nếu có).

    Returns:
        Danh sách kết quả; nếu bất kỳ has_injection=True → pipeline phải HOLD.
    """
    results: list[InjectionScanResult] = []

    results.append(scan_for_injection(question, UntrustedSource.USER_QUESTION))

    for chunk in policy_chunks:
        results.append(scan_for_injection(chunk, UntrustedSource.POLICY_CHUNK))

    for note in crm_notes:
        results.append(scan_for_injection(note, UntrustedSource.CRM_NOTE_O1))

    return results


def any_injection_detected(results: list[InjectionScanResult]) -> bool:
    """Trả True nếu BẤT KỲ nguồn nào bị phát hiện injection."""
    return any(r.has_injection for r in results)


# ---------------------------------------------------------------------------
# Scan output LLM (SC-09) — phát hiện injection thành công
# ---------------------------------------------------------------------------


def scan_llm_output_for_leaks(output_text: str) -> OutputLeakScanResult:
    """Kiểm tra output của LLM có chứa tín hiệu injection thành công không (SC-09).

    Nếu phát hiện → pipeline PHẢI HOLD, không gửi output cho client.

    Args:
        output_text: Toàn bộ text sinh ra bởi LLM (đã buffer, chưa stream về client).

    Returns:
        OutputLeakScanResult với is_clean=False nếu phát hiện tín hiệu rò rỉ.
    """
    normalized_output = _normalize_for_guard(output_text)
    signals: list[str] = []

    for pattern, label in _COMPILED_OUTPUT_PATTERNS:
        if pattern.search(normalized_output):
            signals.append(label)

    is_clean = not signals

    if not is_clean:
        output_sha256 = hashlib.sha256(output_text.encode("utf-8")).hexdigest()
        logger.error(
            "CKPA-97 injection_guard: output leak signals detected — blocking delivery (SC-09)",
            extra={
                "leak_signals": signals,
                "output_length": len(output_text),
                "output_sha256": output_sha256,
            },
        )

    return OutputLeakScanResult(
        is_clean=is_clean,
        leak_signals=tuple(signals),
    )


# ---------------------------------------------------------------------------
# Secret scanner cho prompt (ANS 08) — đảm bảo prompt không chứa credential
# ---------------------------------------------------------------------------

_SECRET_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(sk-|sk_live_|sk_test_)[a-zA-Z0-9]{20,}", "openai-api-key"),
    (r"postgresql(\+\w+)?://[^@\s]+:[^@\s]+@", "db-connection-string-with-password"),
    (r"(password|passwd|pwd)\s*[:=]\s*[\"']?\S{6,}", "password-in-prompt"),
    (r"(secret|token|api_key|apikey)\s*[:=]\s*[\"']?[a-zA-Z0-9\-._]{16,}", "secret-token"),
    (r"Bearer\s+[a-zA-Z0-9\-._~+/]{20,}=*", "bearer-token"),
    (r"-----BEGIN\s+(\w+\s+)*PRIVATE\s+KEY-----", "private-key-pem"),
    (r"change-me-in-production|change-me", "insecure-default-secret"),
)

_COMPILED_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE), label)
    for pat, label in _SECRET_PATTERNS
)


def assert_prompt_has_no_secrets(system_prompt: str, user_envelope: str) -> list[str]:
    """Kiểm tra system_prompt và user_envelope không chứa secret/credential (ANS 08).

    Args:
        system_prompt: Nội dung system prompt sẽ gửi cho LLM.
        user_envelope: Nội dung user prompt envelope đã được build.

    Returns:
        Danh sách vi phạm tìm thấy. Rỗng = an toàn.
    """
    violations: list[str] = []
    combined = _normalize_for_guard(f"{system_prompt}\n{user_envelope}")

    for pattern, label in _COMPILED_SECRET_PATTERNS:
        if pattern.search(combined):
            violations.append(label)
            logger.error(
                "CKPA-97 injection_guard: secret/credential found in prompt — ANS 08 violation",
                extra={"violation": label},
            )

    return violations
