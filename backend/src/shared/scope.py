"""Shared 6D policy scope parser and matcher (DAT 04, ANS 02, KNW 03)."""

from __future__ import annotations

import re

SCOPE_WILDCARDS: frozenset[str] = frozenset({"", "all", "*", "any", "unspecified", "tất cả"})
_SOFT_SCOPE_STOPWORDS: frozenset[str] = frozenset({"all", "and", "or", "of"})
_SCOPE_KEY_ALIASES: dict[str, str] = {"customer_category": "customer_group"}
_COMPANY_VALUE_ALIASES: dict[str, str] = {"songnhat": "sn"}
_ROLE_VALUE_ALIASES: dict[str, str] = {"cs": "crm", "warranty": "cskh"}
_TRANSACTION_SCOPE_ALIASES: dict[str, str] = {
    "quotation_standard": "standard_quotation",
    "crm_contact_update": "contact_update",
}
_HIERARCHICAL_PARENTS: frozenset[str] = frozenset({"b2b", "b2c"})

SCOPE_DIMENSION_LABELS_VI: dict[str, str] = {
    "company": "Công ty",
    "branch": "Chi nhánh",
    "role": "Vai trò",
    "customer_category": "Nhóm KH",
    "product": "Sản phẩm",
    "transaction_scope": "Phạm vi GD",
}

SCOPE_VALUE_CANONICAL_DISPLAY: dict[tuple[str, str], tuple[str, str]] = {
    ("company", "sn"): ("SN", "SongNhat"),
    ("branch", "hcm"): ("HCM", "TP. HCM"),
    ("branch", "hn"): ("HN", "Hà Nội"),
    ("branch", "dn"): ("DN", "Đà Nẵng"),
}

SCOPE_LABELS_VI: dict[str, str] = {
    "all": "Tất cả",
    "sn": "SongNhat",
    "hcm": "TP. HCM",
    "hn": "Hà Nội",
    "dn": "Đà Nẵng",
    "sales": "Kinh doanh",
    "technical_sales": "Kinh doanh Kỹ thuật",
    "inside_sales": "Kinh doanh Nội bộ",
    "service_engineer": "Kỹ sư Dịch vụ",
    "cskh": "Chăm sóc KH / Bảo hành",
    "crm": "Quản trị CRM",
    "manager": "Quản lý",
    "b2b": "B2B",
    "b2b_key_account": "B2B Key Account",
    "b2c": "B2C",
    "vip": "VIP",
    "oem": "OEM",
    "distributor": "Nhà phân phối",
    "end_user": "Khách hàng cuối",
    "industrial": "Thiết bị công nghiệp",
    "motor_3phase": "Động cơ 3 pha",
    "mv_inverter": "Biến tần trung thế",
    "servo": "Hệ thống Servo",
    "plc": "Bộ điều khiển PLC",
    "hmi": "Màn hình HMI",
    "automation_panel": "Tủ điện Tự động hóa",
    "software": "Phần mềm",
    "hardware": "Phần cứng",
    "service": "Dịch vụ",
    "all_commercial": "Thương mại chung",
    "standard_quotation": "Báo giá tiêu chuẩn",
    "standard_discount": "Chiết khấu tiêu chuẩn",
    "contract_conflict": "Xung đột hợp đồng",
    "warranty": "Bảo hành",
    "warranty_claim": "Yêu cầu bảo hành",
    "contact_update": "Cập nhật liên hệ CRM",
    "data_export": "Xuất dữ liệu",
}

DEFAULT_SCOPE_DIMENSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("company", ("SN", "all")),
    ("branch", ("all", "HCM", "HN", "DN")),
    (
        "role",
        (
            "all",
            "sales",
            "cskh",
            "crm",
            "technical_sales",
            "inside_sales",
            "service_engineer",
            "manager",
        ),
    ),
    (
        "customer_category",
        ("all", "b2b", "b2b_key_account", "b2c", "oem", "distributor", "end_user"),
    ),
    (
        "product",
        (
            "all",
            "industrial",
            "motor_3phase",
            "mv_inverter",
            "servo",
            "plc",
            "hmi",
            "automation_panel",
        ),
    ),
    (
        "transaction_scope",
        (
            "all",
            "all_commercial",
            "standard_quotation",
            "standard_discount",
            "warranty_claim",
            "contact_update",
        ),
    ),
)


def format_scope_option(dim_key: str, raw_val: str) -> tuple[str, str]:
    """Return (canonical_wire_value, vietnamese_label) for a normalized 6D scope option."""
    clean = raw_val.strip()
    lowered = clean.lower()
    if (dim_key, lowered) in SCOPE_VALUE_CANONICAL_DISPLAY:
        return SCOPE_VALUE_CANONICAL_DISPLAY[(dim_key, lowered)]
    if lowered == "all":
        return "all", SCOPE_LABELS_VI["all"]
    return clean, SCOPE_LABELS_VI.get(lowered, clean)


def normalize_scope_value(key: str, value: str) -> str:
    """Normalize a single scope dimension value using canonical company/role aliases."""
    norm_key = _SCOPE_KEY_ALIASES.get(key.strip().lower(), key.strip().lower())
    norm_val = value.strip().lower()
    if norm_key == "company":
        return _COMPANY_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "role":
        return _ROLE_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "transaction_scope":
        return _TRANSACTION_SCOPE_ALIASES.get(norm_val, norm_val)
    return norm_val


def parse_scope_6dim(raw_scope: str) -> dict[str, set[str]]:
    """Parse non-wildcard 6D scope dimensions from a semicolon-delimited scope string.

    Supports both ``:`` and ``=`` delimiters, multi-value tokens separated by ``,``,
    ``/``, or ``|``, wildcard filtering, ``customer_category`` -> ``customer_group``
    key aliasing, and canonical ``company`` / ``role`` value aliasing.
    """
    if not raw_scope:
        return {}
    dims: dict[str, set[str]] = {}
    for token in raw_scope.split(";"):
        part = token.strip()
        if not part or (":" not in part and "=" not in part):
            continue
        raw_key, raw_val = re.split(r"[:=]", part, maxsplit=1)
        key = raw_key.strip().lower()
        key = _SCOPE_KEY_ALIASES.get(key, key)
        if not key:
            continue
        vals: set[str] = set()
        for raw_item in re.split(r"[,/|]", raw_val):
            item = raw_item.strip().lower()
            if item in SCOPE_WILDCARDS:
                continue
            item = normalize_scope_value(key, item)
            vals.add(item)
        if vals:
            dims.setdefault(key, set()).update(vals)
    return dims


def scope_matches_filter(
    candidate_scope: str,
    scope_filter: str,
    *,
    soft_dimensions: frozenset[str] = frozenset(),
) -> bool:
    """Return True when candidate_scope satisfies every hard non-wildcard scope_filter dimension."""
    clean_filter = (scope_filter or "").strip().lower()
    clean_candidate = (candidate_scope or "").strip().lower()
    if clean_filter in SCOPE_WILDCARDS or clean_candidate in SCOPE_WILDCARDS:
        return True

    if ":" not in clean_filter and "=" not in clean_filter:
        return clean_filter in clean_candidate

    req_dims = parse_scope_6dim(scope_filter)
    if not req_dims:
        return True

    cand_dims = parse_scope_6dim(candidate_scope)
    if not cand_dims:
        if ":" not in clean_candidate and "=" not in clean_candidate:
            hard_req = {k: vals for k, vals in req_dims.items() if k not in soft_dimensions}
            if not hard_req:
                return True
            return all(any(v in clean_candidate for v in vals) for vals in hard_req.values())
        return True
    for key, req_vals in req_dims.items():
        if key in soft_dimensions:
            continue
        cand_vals = cand_dims.get(key)
        if cand_vals is None:
            continue
        if cand_vals & req_vals:
            continue
        if key == "customer_group" and any(
            cv in _HIERARCHICAL_PARENTS and rv.startswith(f"{cv}_")
            for cv in cand_vals
            for rv in req_vals
        ):
            continue
        return False
    return True


def compute_soft_scope_overlap(
    candidate_scope: str,
    scope_filter: str,
    *,
    dimensions: frozenset[str] = frozenset({"transaction_scope"}),
) -> float:
    """Compute bounded [0.0, 1.0] lexical overlap across soft scope dimensions for ranking."""
    req_dims = parse_scope_6dim(scope_filter)
    cand_dims = parse_scope_6dim(candidate_scope)
    if not req_dims or not cand_dims:
        return 0.0
    scores: list[float] = []
    for dim in dimensions:
        req_vals = req_dims.get(dim)
        cand_vals = cand_dims.get(dim)
        if not req_vals or not cand_vals:
            continue
        if req_vals & cand_vals:
            scores.append(1.0)
            continue
        req_toks = {
            tok
            for val in req_vals
            for tok in re.split(r"[\s_]+", val)
            if tok and tok not in _SOFT_SCOPE_STOPWORDS
        }
        cand_toks = {
            tok
            for val in cand_vals
            for tok in re.split(r"[\s_]+", val)
            if tok and tok not in _SOFT_SCOPE_STOPWORDS
        }
        if req_toks and cand_toks:
            scores.append((len(req_toks & cand_toks) / len(req_toks)) * 0.8)
    return (sum(scores) / len(scores)) if scores else 0.0


def scopes_overlap_6dim(scope_a: str, scope_b: str) -> bool:
    """Return True when two policy/contract 6D scopes can simultaneously match a transaction."""
    clean_a = (scope_a or "").strip().lower()
    clean_b = (scope_b or "").strip().lower()
    if clean_a in SCOPE_WILDCARDS or clean_b in SCOPE_WILDCARDS:
        return True

    dims_a = parse_scope_6dim(scope_a)
    dims_b = parse_scope_6dim(scope_b)
    if not dims_a or not dims_b:
        return True

    for key in set(dims_a.keys()) & set(dims_b.keys()):
        vals_a = dims_a[key]
        vals_b = dims_b[key]
        if vals_a & vals_b:
            continue
        if key == "customer_group" and any(
            (va in _HIERARCHICAL_PARENTS and vb.startswith(f"{va}_"))
            or (vb in _HIERARCHICAL_PARENTS and va.startswith(f"{vb}_"))
            for va in vals_a
            for vb in vals_b
        ):
            continue
        return False
    return True
