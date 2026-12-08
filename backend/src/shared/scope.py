"""Shared 6D policy scope parser and matcher (DAT 04, ANS 02, KNW 03)."""

from __future__ import annotations

import re

SCOPE_WILDCARDS: frozenset[str] = frozenset({"", "all", "*", "any", "unspecified", "tất cả"})
_SCOPE_KEY_ALIASES: dict[str, str] = {"customer_category": "customer_group"}
_COMPANY_VALUE_ALIASES: dict[str, str] = {"songnhat": "sn"}
_ROLE_VALUE_ALIASES: dict[str, str] = {"cs": "crm", "warranty": "cskh"}
_TRANSACTION_SCOPE_ALIASES: dict[str, str] = {
    "quotation_standard": "standard_quotation",
    "crm_contact_update": "contact_update",
}
_HIERARCHICAL_PARENTS: frozenset[str] = frozenset({"b2b", "b2c"})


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


def scope_matches_filter(candidate_scope: str, scope_filter: str) -> bool:
    """Return True when candidate_scope satisfies every non-wildcard scope_filter dimension."""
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
            return all(any(v in clean_candidate for v in vals) for vals in req_dims.values())
        return True
    for key, req_vals in req_dims.items():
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
