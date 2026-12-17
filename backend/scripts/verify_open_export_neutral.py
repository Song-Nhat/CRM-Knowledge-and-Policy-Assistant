"""Standalone Neutral Reader Verifier for OPS 08 open-format ZIP bundles (100% stdlib)."""

import argparse
import csv
import hashlib
import io
import json
import pathlib
import stat
import sys
import zipfile

MAX_ENTRY_BYTES = 50 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024


def _preflight_zip_infos(zf: zipfile.ZipFile) -> tuple[list[str], set[str]]:
    """Inspect ZipInfo central-directory metadata before reading any entry payload."""
    errors: list[str] = []
    seen_names: set[str] = set()
    total_uncompressed_bytes = 0

    for info in zf.infolist():
        name = info.filename
        raw_name = getattr(info, "orig_filename", name)
        candidates = (
            (name, raw_name)
            if isinstance(raw_name, str) and raw_name != name
            else (name,)
        )
        if not name or any("\x00" in cand for cand in candidates):
            errors.append(f"Invalid empty or NUL ZIP entry name: {name!r}.")
            continue
        if any(cand.startswith(("/", "\\")) for cand in candidates):
            errors.append(f"{name}: absolute path is forbidden in ZIP archive.")
        if any("\\" in cand for cand in candidates):
            errors.append(f"{name}: backslash is forbidden in ZIP archive.")
        if any(":" in cand for cand in candidates):
            errors.append(f"{name}: drive letter or colon is forbidden in ZIP archive.")
        if any(".." in cand.replace("\\", "/").split("/") for cand in candidates):
            errors.append(f"{name}: path traversal ('..') is forbidden in ZIP archive.")

        if name in seen_names:
            errors.append(f"{name}: duplicate ZIP entry is forbidden.")
        seen_names.add(name)

        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            errors.append(f"{name}: symlink entry is forbidden in ZIP archive.")

        if info.file_size < 0 or info.file_size > MAX_ENTRY_BYTES:
            errors.append(
                f"{name}: uncompressed size {info.file_size} exceeds limit "
                f"({MAX_ENTRY_BYTES} bytes)."
            )
        else:
            total_uncompressed_bytes += info.file_size

    if total_uncompressed_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
        errors.append(
            f"Cumulative uncompressed ZIP size {total_uncompressed_bytes} exceeds limit "
            f"({MAX_TOTAL_UNCOMPRESSED_BYTES} bytes)."
        )

    return errors, seen_names


def _read_zip_entry_bounded(
    zf: zipfile.ZipFile,
    name: str,
    *,
    remaining_budget: int,
) -> bytes:
    """Validate ZipInfo metadata via getinfo and stream payload under strict size caps."""
    info = zf.getinfo(name)
    if stat.S_ISLNK(info.external_attr >> 16):
        raise ValueError(f"{name}: symlink entry is forbidden in ZIP archive.")
    cap = min(MAX_ENTRY_BYTES, remaining_budget)
    if info.file_size < 0 or info.file_size > cap:
        raise ValueError(
            f"{name}: uncompressed size {info.file_size} exceeds allowed budget ({cap} bytes)."
        )

    chunks: list[bytes] = []
    total_read = 0
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(_READ_CHUNK_BYTES)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > cap:
                raise ValueError(
                    f"{name}: decompressed stream exceeds allowed budget ({cap} bytes)."
                )
            chunks.append(chunk)
    return b"".join(chunks)


def verify_open_export_zip(zip_path: pathlib.Path) -> tuple[bool, dict[str, object]]:
    """Verify OPS 08 ZIP bundle integrity, manifest schema, SHA-256 hashes, and row counts."""
    errors: list[str] = []
    if not zip_path.is_file():
        return False, {
            "status": "FAIL",
            "zip_path": str(zip_path),
            "errors": ["ZIP file not found."],
        }

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            preflight_errors, names = _preflight_zip_infos(zf)
            if preflight_errors:
                return False, {
                    "status": "FAIL",
                    "zip_path": str(zip_path),
                    "errors": preflight_errors,
                }

            if "manifest.json" not in names:
                return False, {
                    "status": "FAIL",
                    "zip_path": str(zip_path),
                    "errors": ["manifest.json missing from ZIP archive."],
                }

            remaining_budget = MAX_TOTAL_UNCOMPRESSED_BYTES
            try:
                manifest_raw = _read_zip_entry_bounded(
                    zf, "manifest.json", remaining_budget=remaining_budget
                )
                remaining_budget -= len(manifest_raw)
                manifest = json.loads(manifest_raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                return False, {
                    "status": "FAIL",
                    "zip_path": str(zip_path),
                    "errors": [f"Invalid manifest.json: {exc}"],
                }

            if not isinstance(manifest, dict):
                return False, {
                    "status": "FAIL",
                    "zip_path": str(zip_path),
                    "errors": ["manifest.json must be a JSON object."],
                }

            required_keys = (
                "schema_version",
                "format",
                "timezone",
                "exported_at_vn",
                "exported_by_role",
                "o1_customer_records_excluded",
                "audit_logs_included",
                "files",
            )
            for key in required_keys:
                if key not in manifest:
                    errors.append(f"manifest.json missing required key: {key}")

            if manifest.get("o1_customer_records_excluded") is not True:
                errors.append("manifest.o1_customer_records_excluded must be strictly True.")

            audit_included = manifest.get("audit_logs_included")
            if not isinstance(audit_included, bool):
                errors.append("manifest.audit_logs_included must be a boolean.")

            files = manifest.get("files")
            if not isinstance(files, list) or not files:
                errors.append("manifest.files must be a non-empty list.")
                files = []

            seen_paths: set[str] = set()
            verified_files: list[dict[str, object]] = []

            for entry in files:
                if not isinstance(entry, dict):
                    errors.append("Each manifest.files entry must be an object.")
                    continue
                path = entry.get("path")
                fmt = entry.get("format")
                expected_rows = entry.get("rows")
                expected_bytes = entry.get("bytes")
                expected_sha = entry.get("sha256")

                if not isinstance(path, str) or not path:
                    errors.append("Manifest entry missing valid path.")
                    continue
                if path in seen_paths:
                    errors.append(f"Duplicate path in manifest.files: {path}")
                    continue
                seen_paths.add(path)

                if fmt not in ("csv", "jsonl"):
                    errors.append(f"{path}: unsupported format {fmt!r}.")
                    continue
                if (
                    isinstance(expected_rows, bool)
                    or not isinstance(expected_rows, int)
                    or expected_rows < 0
                ):
                    errors.append(f"{path}: invalid rows count {expected_rows!r}.")
                    continue
                if (
                    isinstance(expected_bytes, bool)
                    or not isinstance(expected_bytes, int)
                    or expected_bytes < 0
                ):
                    errors.append(f"{path}: invalid bytes count {expected_bytes!r}.")
                    continue
                if not isinstance(expected_sha, str) or len(expected_sha) != 64:
                    errors.append(f"{path}: invalid sha256 digest {expected_sha!r}.")
                    continue

                if path not in names:
                    errors.append(f"{path}: listed in manifest.json but missing from ZIP.")
                    continue

                try:
                    raw = _read_zip_entry_bounded(zf, path, remaining_budget=remaining_budget)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                remaining_budget -= len(raw)
                actual_bytes = len(raw)
                if actual_bytes != expected_bytes:
                    errors.append(
                        f"{path}: byte length mismatch "
                        f"(expected {expected_bytes}, got {actual_bytes})."
                    )

                actual_sha = hashlib.sha256(raw).hexdigest()
                if actual_sha != expected_sha:
                    errors.append(
                        f"{path}: sha256 mismatch (expected {expected_sha}, got {actual_sha})."
                    )

                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    errors.append(f"{path}: invalid UTF-8 payload ({exc}).")
                    continue

                actual_rows = 0
                if fmt == "csv":
                    reader = csv.DictReader(io.StringIO(text, newline=""))
                    if not reader.fieldnames:
                        errors.append(f"{path}: CSV missing header row.")
                        continue
                    for idx, row in enumerate(reader, start=1):
                        if None in row or any(val is None for val in row.values()):
                            errors.append(f"{path}: malformed CSV columns at row {idx}.")
                            break
                        actual_rows += 1
                else:
                    lines = text.splitlines()
                    for idx, line in enumerate(lines, start=1):
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError as exc:
                            errors.append(f"{path}: invalid JSON at line {idx} ({exc}).")
                            break
                        if not isinstance(obj, dict):
                            errors.append(f"{path}: JSONL line {idx} must be a JSON object.")
                            break
                        actual_rows += 1

                if actual_rows != expected_rows:
                    errors.append(
                        f"{path}: row count mismatch (expected {expected_rows}, got {actual_rows})."
                    )

                verified_files.append(
                    {
                        "path": path,
                        "format": fmt,
                        "rows": actual_rows,
                        "bytes": actual_bytes,
                        "sha256": actual_sha,
                    }
                )

            if audit_included is True:
                if "audit_logs.jsonl" not in seen_paths or "audit_logs.jsonl" not in names:
                    errors.append("audit_logs_included=True but audit_logs.jsonl is missing.")
            elif audit_included is False:
                if "audit_logs.jsonl" in seen_paths or "audit_logs.jsonl" in names:
                    errors.append("audit_logs_included=False but audit_logs.jsonl is present.")

            unexpected = sorted(names - seen_paths - {"manifest.json"})
            if unexpected:
                errors.append(f"Unexpected unmanifested ZIP entries: {unexpected}")

            passed = len(errors) == 0
            return passed, {
                "status": "PASS" if passed else "FAIL",
                "zip_path": str(zip_path),
                "schema_version": manifest.get("schema_version"),
                "o1_customer_records_excluded": manifest.get("o1_customer_records_excluded"),
                "audit_logs_included": audit_included,
                "verified_files": verified_files,
                "errors": errors,
            }
    except (zipfile.BadZipFile, OSError) as exc:
        return False, {
            "status": "FAIL",
            "zip_path": str(zip_path),
            "errors": [f"Cannot read ZIP archive: {exc}"],
        }


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for neutral open-export verification."""
    parser = argparse.ArgumentParser(
        description="Stdlib-only Neutral Reader Verifier for OPS 08 open-exit ZIP bundles."
    )
    parser.add_argument("zip_path_pos", nargs="?", help="Path to OPS 08 ZIP archive.")
    parser.add_argument("--zip-path", dest="zip_path", help="Path to OPS 08 ZIP archive.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run neutral verification and exit 0 on PASS or 1 on any error/tamper."""
    args = build_parser().parse_args(argv)
    raw_path = args.zip_path or args.zip_path_pos
    if not raw_path:
        print(
            json.dumps({"status": "FAIL", "errors": ["Missing --zip-path argument."]}, indent=2),
            file=sys.stderr,
        )
        return 1
    passed, report = verify_open_export_zip(pathlib.Path(raw_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
