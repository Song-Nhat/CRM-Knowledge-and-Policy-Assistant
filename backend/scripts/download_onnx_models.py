"""Download and verify pinned offline ONNX retrieval & reranker models (IPv4-safe)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_MANIFEST = _BACKEND_ROOT / "models" / "model_manifest.json"
_DEFAULT_OUTPUT_DIR = _BACKEND_ROOT / "models"
_HEX64_CHARS = frozenset("0123456789abcdef")


def _enable_ipv4_only_dns() -> None:
    """Force IPv4 resolution to avoid broken IPv6 timeouts when fetching from HuggingFace."""
    orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_getaddrinfo(
        host: Any,
        port: Any,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[Any]:
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = _ipv4_getaddrinfo  # type: ignore[assignment]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _is_valid_sha256(value: str) -> bool:
    cleaned = value.strip().lower()
    return len(cleaned) == 64 and all(ch in _HEX64_CHARS for ch in cleaned)


def _download_file(url: str, dest_path: Path, *, max_attempts: int = 3) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(f".{dest_path.name}.tmp.{os.getpid()}")
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "ckpa-onnx-model-downloader/1.0"},
            )
            with urllib.request.urlopen(req, timeout=120) as resp, tmp_path.open("wb") as out:
                while chunk := resp.read(1024 * 1024):
                    out.write(chunk)
            tmp_path.replace(dest_path)
            return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            print(
                f"Download attempt {attempt}/{max_attempts} failed for {url}: {exc}",
                file=sys.stderr,
            )
    raise RuntimeError(f"Failed to download {url} after {max_attempts} attempts: {last_error}")


def process_manifest(
    *,
    output_dir: Path,
    manifest_path: Path,
    verify_only: bool,
    write_checksums: bool,
    include_optional: bool = False,
) -> dict[str, object]:
    """Verify existing model artifacts and optionally download or pin missing/updated files."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    models = manifest.get("models")
    if not isinstance(models, list) or not models:
        raise ValueError(f"Invalid manifest at {manifest_path}: 'models' must be a non-empty list.")

    if not verify_only:
        _enable_ipv4_only_dns()

    verified_count = 0
    downloaded_count = 0
    errors: list[str] = []

    for model in models:
        if not bool(model.get("required", True)) and not include_optional:
            continue
        name = str(model["name"])
        repo_id = str(model["repo_id"])
        revision = str(model.get("revision") or "main")
        model_dir = output_dir / name

        for entry in model.get("files", []):
            remote_path = str(entry["remote_path"])
            local_name = str(entry["local_name"])
            expected_sha = str(entry.get("sha256") or "").strip().lower()
            target_path = model_dir / local_name
            url = f"https://huggingface.co/{repo_id}/resolve/{revision}/{remote_path}"

            if verify_only:
                if not target_path.is_file():
                    errors.append(f"MISSING: {target_path}")
                    continue
                if not _is_valid_sha256(expected_sha):
                    errors.append(f"UNPINNED_SHA256: {name}/{local_name}")
                    continue
                actual_sha = _sha256_file(target_path)
                if actual_sha != expected_sha:
                    errors.append(
                        f"SHA256_MISMATCH: {target_path} expected={expected_sha} "
                        f"actual={actual_sha}"
                    )
                    continue
                verified_count += 1
                continue

            needs_download = True
            if target_path.is_file():
                actual_sha = _sha256_file(target_path)
                if _is_valid_sha256(expected_sha) and actual_sha == expected_sha:
                    needs_download = False
                elif write_checksums and not _is_valid_sha256(expected_sha):
                    needs_download = False

            if needs_download:
                print(f"Downloading {repo_id}/{remote_path} -> {target_path} ...")
                _download_file(url, target_path)
                downloaded_count += 1

            actual_sha = _sha256_file(target_path)
            actual_size = target_path.stat().st_size

            if write_checksums:
                entry["sha256"] = actual_sha
                entry["size_bytes"] = actual_size
            else:
                if not _is_valid_sha256(expected_sha):
                    errors.append(f"UNPINNED_SHA256: {name}/{local_name} (actual={actual_sha})")
                    continue
                if actual_sha != expected_sha:
                    target_path.unlink(missing_ok=True)
                    errors.append(
                        f"SHA256_MISMATCH: {target_path} expected={expected_sha} "
                        f"actual={actual_sha}"
                    )
                    continue
            verified_count += 1

    if write_checksums and not verify_only:
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    if errors:
        raise RuntimeError("Model verification failed:\n" + "\n".join(errors))

    return {
        "status": "ok",
        "verified_files": verified_count,
        "downloaded_files": downloaded_count,
        "output_dir": str(output_dir),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download and verify pinned offline ONNX retrieval/reranker models."
    )
    parser.add_argument("--output-dir", default=str(_DEFAULT_OUTPUT_DIR))
    parser.add_argument("--manifest", default=str(_DEFAULT_MANIFEST))
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--write-checksums", action="store_true")
    parser.add_argument("--include-optional", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = process_manifest(
            output_dir=Path(args.output_dir),
            manifest_path=Path(args.manifest),
            verify_only=bool(args.verify_only),
            write_checksums=bool(args.write_checksums),
            include_optional=bool(args.include_optional),
        )
    except Exception as exc:
        err_payload = json.dumps({"status": "error", "detail": str(exc)}, ensure_ascii=False)
        print(err_payload, file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
