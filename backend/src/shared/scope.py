"""Shared 6D policy scope parser and matcher (DAT 04, ANS 02, KNW 03)."""

from __future__ import annotations

import re
from functools import lru_cache

_SCOPE_KV_SPLIT_RE = re.compile(r"[:=]")
_SCOPE_VAL_SPLIT_RE = re.compile(r"[,/|]")
_SCOPE_TOKEN_SPLIT_RE = re.compile(r"[\s_&]+")

SCOPE_WILDCARDS: frozenset[str] = frozenset(
    {
        "",
        "all",
        "*",
        "any",
        "unspecified",
        "tất cả",
        "tất_cả",
        "tat_ca",
        "toàn quốc",
        "toàn_quốc",
        "toan quoc",
        "toan_quoc",
        "nationwide",
        "vn",
        "vietnam",
        "all_branches",
        "all_roles",
        "all_products",
        "all_customers",
        "chung",
        "general",
        "toàn hệ thống",
        "toan he thong",
        "all_company",
        "both",
    }
)
_SOFT_SCOPE_STOPWORDS: frozenset[str] = frozenset({"all", "and", "or", "of"})
_SCOPE_KEY_ALIASES: dict[str, str] = {"customer_category": "customer_group"}
_COMPANY_VALUE_ALIASES: dict[str, str] = {
    "songnhat": "sn",
    "song nhat": "sn",
    "song_nhat": "sn",
    "song nhật": "sn",
    "song_nhật": "sn",
    "công ty song nhật": "sn",
    "cong ty song nhat": "sn",
    "sn_vn": "sn",
}
_BRANCH_VALUE_ALIASES: dict[str, str] = {
    "tp.hcm": "hcm",
    "tp hcm": "hcm",
    "tp_hcm": "hcm",
    "tphcm": "hcm",
    "hồ chí minh": "hcm",
    "ho chi minh": "hcm",
    "ho_chi_minh": "hcm",
    "tp. hồ chí minh": "hcm",
    "tp hồ chí minh": "hcm",
    "sài gòn": "hcm",
    "sai gon": "hcm",
    "saigon": "hcm",
    "miền nam": "hcm",
    "mien nam": "hcm",
    "mien_nam": "hcm",
    "south": "hcm",
    "hà nội": "hn",
    "ha noi": "hn",
    "ha_noi": "hn",
    "miền bắc": "hn",
    "mien bac": "hn",
    "mien_bac": "hn",
    "north": "hn",
    "đà nẵng": "dn",
    "da nang": "dn",
    "da_nang": "dn",
    "đn": "dn",
    "miền trung": "dn",
    "mien trung": "dn",
    "mien_trung": "dn",
    "central": "dn",
}
_ROLE_VALUE_ALIASES: dict[str, str] = {
    "cs": "crm",
    "crm_staff": "crm",
    "crm_data": "crm",
    "customer_data": "crm",
    "quan_tri_crm": "crm",
    "quản trị crm": "crm",
    "warranty": "cskh",
    "warranty_staff": "cskh",
    "cskh_staff": "cskh",
    "service": "cskh",
    "service_engineer": "cskh",
    "customer_service": "cskh",
    "customer_support": "cskh",
    "chăm sóc khách hàng": "cskh",
    "bảo hành": "cskh",
    "bao_hanh": "cskh",
    "sales_staff": "sales",
    "sales_rep": "sales",
    "sales_executive": "sales",
    "technical_sales": "sales",
    "inside_sales": "sales",
    "commercial": "sales",
    "kinh_doanh": "sales",
    "kinh doanh": "sales",
    "cvkd": "sales",
    "reader": "all",
    "staff": "all",
    "employee": "all",
    "user": "all",
    "nhân viên": "all",
    "nhan_vien": "all",
}
_ROLE_DEPARTMENT_FAMILIES: dict[str, frozenset[str]] = {
    "sales": frozenset({"sales", "sales_manager", "sales_director"}),
    "crm": frozenset({"crm", "crm_admin", "crm_manager", "crm_director"}),
    "cskh": frozenset({"cskh", "service_manager", "service_director"}),
}
_PRODUCT_VALUE_ALIASES: dict[str, str] = {
    "motor": "motor_3phase",
    "3_phase_motor": "motor_3phase",
    "dong_co_3_pha": "motor_3phase",
    "động cơ 3 pha": "motor_3phase",
    "động cơ công nghiệp 3 pha": "motor_3phase",
    "inverter": "mv_inverter",
    "bien_tan": "mv_inverter",
    "bien_tan_trung_the": "mv_inverter",
    "biến tần": "mv_inverter",
    "biến tần trung thế": "mv_inverter",
    "ex_d": "explosion_proof_motor",
    "ex-d": "explosion_proof_motor",
    "dong_co_phong_no": "explosion_proof_motor",
    "động cơ phòng nổ": "explosion_proof_motor",
    "hop_giam_toc": "gearbox",
    "hộp giảm tốc": "gearbox",
    "bo_truyen_dong": "gearbox",
    "bộ truyền động bánh răng": "gearbox",
    "phu_tung": "spare_parts",
    "phụ tùng": "spare_parts",
    "industrial_equipment": "industrial",
    "thiet_bi_cong_nghiep": "industrial",
    "thiết bị công nghiệp": "industrial",
}
_PRODUCT_PARENT_CHILDREN: dict[str, frozenset[str]] = {
    "industrial": frozenset(
        {
            "motor_3phase",
            "mv_inverter",
            "explosion_proof_motor",
            "gearbox",
            "spare_parts",
            "servo",
            "plc",
            "hmi",
            "automation_panel",
            "hardware",
            "equipment",
        }
    ),
}
_TRANSACTION_SCOPE_ALIASES: dict[str, str] = {
    "quotation_standard": "standard_quotation",
    "crm_contact_update": "contact_update",
    "future_policy": "dated_or_future_quotation",
    "historical_transaction": "historical_policy",
    "permissions_&_withdrawal": "permissions_withdrawal",
}
_TRANSACTION_SCOPE_PARENT_CHILDREN: dict[str, frozenset[str]] = {
    "tier1_internal_routing": frozenset({"warranty_intake", "warranty_intake_docs"}),
}
_CONFLICT_TRANSACTION_SCOPES: frozenset[str] = frozenset(
    {"contract_conflict", "oem_contract_conflict", "vip_no_waiver_and_conflict"}
)
_HIERARCHICAL_PARENTS: frozenset[str] = frozenset({"b2b", "b2c"})
_DISTINCT_CONFLICT_CUSTOMER_GROUPS: frozenset[str] = frozenset({"oem"})
_B2B_CHILD_SEGMENTS: frozenset[str] = frozenset(
    {
        "b2b_key_account",
        "b2b_enterprise",
        "b2b_factory",
        "b2b_project",
        "b2b_distributor",
        "factory_project",
        "distributor_tier1",
        "enterprise",
        "corporate",
        "factory",
        "distributor",
        "project",
        "vip",
        "key_account",
        "oem",
        "doanh_nghiep",
        "doanh nghiệp",
        "nha_may",
        "nhà máy",
        "dai_ly",
        "đại lý",
    }
)
_B2C_SEGMENTS: frozenset[str] = frozenset(
    {"b2c", "retail", "individual", "ca_nhan", "cá nhân"}
)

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


def _customer_segment_family(value: str) -> str | None:
    """Classify a normalized customer_group token into canonical 'b2b' or 'b2c' family."""
    val = value.strip().lower()
    if val == "b2b" or val.startswith("b2b_") or val in _B2B_CHILD_SEGMENTS:
        return "b2b"
    if val == "b2c" or val.startswith("b2c_") or val in _B2C_SEGMENTS:
        return "b2c"
    return None


def _role_department_family(value: str) -> str | None:
    """Map canonical role/manager tokens to their department family when known."""
    val = value.strip().lower()
    for dept, members in _ROLE_DEPARTMENT_FAMILIES.items():
        if val in members:
            return dept
    return None


def _product_parent_covers(parent_val: str, child_val: str) -> bool:
    """Return True when parent_val (e.g. 'industrial') covers child_val (e.g. 'motor_3phase')."""
    children = _PRODUCT_PARENT_CHILDREN.get(parent_val)
    return bool(children and child_val in children)


def normalize_scope_value(key: str, value: str) -> str:
    """Normalize a single scope dimension value using canonical aliases."""
    norm_key = _SCOPE_KEY_ALIASES.get(key.strip().lower(), key.strip().lower())
    norm_val = value.strip().lower()
    if norm_key == "company":
        return _COMPANY_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "branch":
        return _BRANCH_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "role":
        return _ROLE_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "product":
        return _PRODUCT_VALUE_ALIASES.get(norm_val, norm_val)
    if norm_key == "transaction_scope":
        return _TRANSACTION_SCOPE_ALIASES.get(norm_val, norm_val)
    return norm_val


def scope_dim_value_matches(dim_key: str, request_val: str, policy_val: str) -> bool:
    """Return True when policy_val covers request_val for a single 6D scope dimension."""
    norm_key = _SCOPE_KEY_ALIASES.get(dim_key.strip().lower(), dim_key.strip().lower())
    canon_policy = normalize_scope_value(norm_key, policy_val)
    canon_request = normalize_scope_value(norm_key, request_val)
    if canon_policy in SCOPE_WILDCARDS or canon_request in SCOPE_WILDCARDS:
        return True
    if canon_policy == canon_request:
        return True
    if norm_key == "customer_group":
        return canon_policy in _HIERARCHICAL_PARENTS and (
            canon_request.startswith(f"{canon_policy}_")
            or _customer_segment_family(canon_request) == canon_policy
        )
    if norm_key == "product":
        return _product_parent_covers(canon_policy, canon_request)
    if norm_key == "role":
        p_dept = _role_department_family(canon_policy)
        r_dept = _role_department_family(canon_request)
        return bool(p_dept and r_dept and p_dept == r_dept)
    if norm_key == "transaction_scope":
        children = _TRANSACTION_SCOPE_PARENT_CHILDREN.get(canon_policy)
        return bool(children and canon_request in children)
    return False


@lru_cache(maxsize=512)
def _parse_scope_6dim_cached(raw_scope: str) -> dict[str, frozenset[str]]:
    """Parse and cache non-wildcard 6D scope dimensions as read-only frozensets."""
    if not raw_scope:
        return {}
    dims: dict[str, set[str]] = {}
    for token in raw_scope.split(";"):
        part = token.strip()
        if not part or (":" not in part and "=" not in part):
            continue
        raw_key, raw_val = _SCOPE_KV_SPLIT_RE.split(part, maxsplit=1)
        key = raw_key.strip().lower()
        key = _SCOPE_KEY_ALIASES.get(key, key)
        if not key:
            continue
        vals: set[str] = set()
        has_wildcard = False
        for raw_item in _SCOPE_VAL_SPLIT_RE.split(raw_val):
            item = raw_item.strip().lower()
            if not item:
                continue
            if item in SCOPE_WILDCARDS:
                has_wildcard = True
                break
            item = normalize_scope_value(key, item)
            if item in SCOPE_WILDCARDS:
                has_wildcard = True
                break
            vals.add(item)
        if not has_wildcard and vals:
            dims.setdefault(key, set()).update(vals)
    return {k: frozenset(v) for k, v in dims.items()}


def parse_scope_6dim(raw_scope: str) -> dict[str, set[str]]:
    """Parse non-wildcard 6D scope dimensions from a semicolon-delimited scope string.

    Supports both ``:`` and ``=`` delimiters, multi-value tokens separated by ``,``,
    ``/``, or ``|``, wildcard filtering, ``customer_category`` -> ``customer_group``
    key aliasing, and canonical ``company`` / ``branch`` / ``role`` / ``product`` aliasing.
    """
    return {k: set(v) for k, v in _parse_scope_6dim_cached(raw_scope).items()}


def _has_malformed_delimited_scope_token(raw_scope: str) -> bool:
    """Return True if a delimited scope string contains empty keys, empty values, or bad tokens."""
    has_valid_pair = False
    for token in raw_scope.split(";"):
        part = token.strip()
        if not part:
            continue
        if ":" not in part and "=" not in part:
            return True
        raw_key, raw_val = _SCOPE_KV_SPLIT_RE.split(part, maxsplit=1)
        if not raw_key.strip():
            return True
        items = [item.strip() for item in _SCOPE_VAL_SPLIT_RE.split(raw_val) if item.strip()]
        if not items:
            return True
        has_valid_pair = True
    return not has_valid_pair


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

    req_dims = _parse_scope_6dim_cached(scope_filter)
    if not req_dims:
        return True

    if (":" in clean_candidate or "=" in clean_candidate) and _has_malformed_delimited_scope_token(
        candidate_scope
    ):
        return False

    normalized_soft = frozenset(
        _SCOPE_KEY_ALIASES.get(d.strip().lower(), d.strip().lower()) for d in soft_dimensions
    )
    cand_dims = _parse_scope_6dim_cached(candidate_scope)
    if not cand_dims:
        if ":" not in clean_candidate and "=" not in clean_candidate:
            hard_req = {k: vals for k, vals in req_dims.items() if k not in normalized_soft}
            if not hard_req:
                return True
            return all(any(v in clean_candidate for v in vals) for vals in hard_req.values())
        return True
    for key, req_vals in req_dims.items():
        cand_vals = cand_dims.get(key)
        if cand_vals is None:
            continue
        if key == "customer_group":
            cand_fams = {f for cv in cand_vals if (f := _customer_segment_family(cv))}
            req_fams = {f for rv in req_vals if (f := _customer_segment_family(rv))}
            if cand_fams and req_fams and not (cand_fams & req_fams):
                # Never cross b2b <-> b2c boundary even in soft retrieval mode.
                return False
            if key in normalized_soft:
                continue
            if cand_vals & req_vals:
                continue
            if any(
                cv in _HIERARCHICAL_PARENTS
                and (rv.startswith(f"{cv}_") or _customer_segment_family(rv) == cv)
                for cv in cand_vals
                for rv in req_vals
            ):
                continue
            return False
        if key in normalized_soft:
            continue
        if cand_vals & req_vals:
            continue
        if key == "product" and any(
            _product_parent_covers(cv, rv) for cv in cand_vals for rv in req_vals
        ):
            continue
        if key == "role":
            cand_depts = {d for cv in cand_vals if (d := _role_department_family(cv))}
            req_depts = {d for rv in req_vals if (d := _role_department_family(rv))}
            if cand_depts and req_depts and (cand_depts & req_depts):
                continue
        return False
    return True


_WILDCARD_SOFT_SCORE = 0.25


def _score_soft_dimension(
    dim: str,
    req_vals: frozenset[str],
    cand_vals: frozenset[str] | None,
) -> float:
    """Score one requested soft 6D dimension against candidate values (or wildcard)."""
    if not cand_vals:
        return _WILDCARD_SOFT_SCORE
    if req_vals & cand_vals:
        return 1.0
    if dim == "role":
        cand_depts = {d for cv in cand_vals if (d := _role_department_family(cv))}
        req_depts = {d for rv in req_vals if (d := _role_department_family(rv))}
        return 0.85 if (cand_depts and req_depts and (cand_depts & req_depts)) else 0.0
    if dim == "product" and any(
        _product_parent_covers(cv, rv) or _product_parent_covers(rv, cv)
        for cv in cand_vals
        for rv in req_vals
    ):
        return 0.65
    if dim == "customer_group":
        cand_fams = {f for cv in cand_vals if (f := _customer_segment_family(cv))}
        req_fams = {f for rv in req_vals if (f := _customer_segment_family(rv))}
        if cand_fams and req_fams and (cand_fams & req_fams):
            return 0.65
    req_toks = {
        tok
        for val in req_vals
        for tok in _SCOPE_TOKEN_SPLIT_RE.split(val)
        if tok and tok not in _SOFT_SCOPE_STOPWORDS
    }
    cand_toks = {
        tok
        for val in cand_vals
        for tok in _SCOPE_TOKEN_SPLIT_RE.split(val)
        if tok and tok not in _SOFT_SCOPE_STOPWORDS
    }
    if req_toks and cand_toks:
        return (len(req_toks & cand_toks) / len(req_toks)) * 0.8
    return 0.0


def compute_soft_scope_overlap(
    candidate_scope: str,
    scope_filter: str,
    *,
    dimensions: frozenset[str] = frozenset({"transaction_scope"}),
) -> float:
    """Compute bounded [0.0, 1.0] hierarchical + lexical overlap across soft scope dimensions.

    The denominator spans only requested non-wildcard dimensions in ``dimensions`` so
    request-side wildcards (``all``) never deflate explicit matches, and candidate-side
    wildcards receive bounded partial credit (0.25) over the full active denominator
    instead of shrinking the denominator and inflating wildcard scores above explicit matches.
    """
    clean_cand = (candidate_scope or "").strip().lower()
    clean_req = (scope_filter or "").strip().lower()
    if not clean_cand or not clean_req:
        return 0.0
    req_dims = _parse_scope_6dim_cached(scope_filter)
    normalized_dims = frozenset(
        _SCOPE_KEY_ALIASES.get(d.strip().lower(), d.strip().lower()) for d in dimensions
    )
    active_req_dims = [dim for dim in normalized_dims if req_dims.get(dim)]
    if not active_req_dims:
        return 0.0
    cand_dims = _parse_scope_6dim_cached(candidate_scope)
    cand_valid = (
        bool(cand_dims)
        or clean_cand in SCOPE_WILDCARDS
        or ":" in clean_cand
        or "=" in clean_cand
    )
    if not cand_valid:
        return 0.0
    total = sum(
        _score_soft_dimension(dim, req_dims[dim], cand_dims.get(dim))
        for dim in active_req_dims
    )
    return total / len(active_req_dims)


def scopes_overlap_6dim(scope_a: str, scope_b: str) -> bool:
    """Return True when two policy/contract 6D scopes can simultaneously match a transaction."""
    clean_a = (scope_a or "").strip().lower()
    clean_b = (scope_b or "").strip().lower()
    if clean_a in SCOPE_WILDCARDS or clean_b in SCOPE_WILDCARDS:
        return True

    dims_a = _parse_scope_6dim_cached(scope_a)
    dims_b = _parse_scope_6dim_cached(scope_b)
    if not dims_a or not dims_b:
        return True

    for key in set(dims_a.keys()) & set(dims_b.keys()):
        vals_a = dims_a[key]
        vals_b = dims_b[key]
        if vals_a & vals_b:
            continue
        if key == "customer_group" and any(
            (
                va in _HIERARCHICAL_PARENTS
                and vb not in _DISTINCT_CONFLICT_CUSTOMER_GROUPS
                and (vb.startswith(f"{va}_") or _customer_segment_family(vb) == va)
            )
            or (
                vb in _HIERARCHICAL_PARENTS
                and va not in _DISTINCT_CONFLICT_CUSTOMER_GROUPS
                and (va.startswith(f"{vb}_") or _customer_segment_family(va) == vb)
            )
            for va in vals_a
            for vb in vals_b
        ):
            continue
        if key == "product" and any(
            _product_parent_covers(va, vb) or _product_parent_covers(vb, va)
            for va in vals_a
            for vb in vals_b
        ):
            continue
        if key == "role":
            depts_a = {d for va in vals_a if (d := _role_department_family(va))}
            depts_b = {d for vb in vals_b if (d := _role_department_family(vb))}
            if depts_a and depts_b and (depts_a & depts_b):
                continue
        if key == "transaction_scope":
            if (vals_a & _CONFLICT_TRANSACTION_SCOPES) or (
                vals_b & _CONFLICT_TRANSACTION_SCOPES
            ):
                continue
            if any(
                (
                    va in _TRANSACTION_SCOPE_PARENT_CHILDREN
                    and vb in _TRANSACTION_SCOPE_PARENT_CHILDREN[va]
                )
                or (
                    vb in _TRANSACTION_SCOPE_PARENT_CHILDREN
                    and va in _TRANSACTION_SCOPE_PARENT_CHILDREN[vb]
                )
                for va in vals_a
                for vb in vals_b
            ):
                continue
        return False
    return True
