#!/usr/bin/env python3
"""
AEGIS live API smoke/capability test script.

Requires a running AEGIS backend (default: http://127.0.0.1:8000/api).
Auth token resolution order:
  1. AEGIS_API_TOKEN environment variable
  2. server.api_token in backend/config.yaml (if present)

Exits with status 0 only when all executed checks pass; otherwise exits 1.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a backend dependency
    yaml = None

BASE_URL = os.environ.get("AEGIS_BASE_URL", "http://127.0.0.1:8000/api").rstrip("/")
CONFIG_PATH = Path(__file__).resolve().parent / "backend" / "config.yaml"

RESULTS: List[Tuple[str, str, str]] = []  # (name, status: PASS|FAIL|SKIP, detail)


def resolve_api_token() -> Optional[str]:
    """Return Bearer token from env or backend/config.yaml, if configured."""
    env_tok = os.environ.get("AEGIS_API_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if yaml is not None and CONFIG_PATH.is_file():
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as fh:
                cfg = yaml.safe_load(fh) or {}
            cfg_tok = str((cfg.get("server") or {}).get("api_token") or "").strip()
            if cfg_tok:
                return cfg_tok
        except Exception as exc:
            print(f"Warning: could not read {CONFIG_PATH}: {exc}", file=sys.stderr)
    return None


def build_headers(token: Optional[str]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def record(name: str, status: str, detail: str = "") -> None:
    RESULTS.append((name, status, detail))
    suffix = f" - {detail}" if detail else ""
    print(f"[{status}] {name}{suffix}")


def make_request(
    method: str,
    endpoint: str,
    headers: Dict[str, str],
    **kwargs: Any,
) -> Tuple[bool, Optional[int], Any]:
    """Execute an API request and return (ok, status_code, json_or_error)."""
    url = f"{BASE_URL}/{endpoint.lstrip('/')}"
    merged_headers = {**headers, **kwargs.pop("headers", {})}
    try:
        response = requests.request(
            method,
            url,
            headers=merged_headers,
            timeout=kwargs.pop("timeout", 15),
            **kwargs,
        )
        try:
            payload: Any = response.json()
        except ValueError:
            payload = {"raw_text": response.text[:500]}

        if 200 <= response.status_code < 300:
            return True, response.status_code, payload
        return False, response.status_code, payload
    except requests.exceptions.RequestException as exc:
        return False, None, {"error": str(exc)}


def assert_ok(name: str, ok: bool, status_code: Optional[int], payload: Any) -> bool:
    if (
        ok
        and not (isinstance(payload, dict) and (payload.get("error") or payload.get("success") is False))
    ):
        record(name, "PASS", f"HTTP {status_code}")
        return True
    detail = json.dumps(payload, default=str)[:300]
    record(name, "FAIL", f"HTTP {status_code}: {detail}")
    return False


def create_test_env() -> Dict[str, str]:
    """Create isolated test files in a temporary subdir allowed by default policy."""
    custom_dir = os.environ.get("AEGIS_TEST_DIR", "").strip()
    if custom_dir:
        base_dir = os.path.abspath(os.path.expanduser(custom_dir))
        os.makedirs(base_dir, exist_ok=True)
    else:
        base_dir = os.path.expanduser("~")
    test_dir = tempfile.mkdtemp(prefix="aegis_cap_test_", dir=base_dir)

    paths = {
        "test_dir": test_dir,
        "dummy_text": os.path.join(test_dir, "aegis_test_file.txt"),
        "dummy_doc": os.path.join(test_dir, "aegis_document.txt"),
        "new_file": os.path.join(test_dir, "aegis_created_file.txt"),
        "new_dir": os.path.join(test_dir, "aegis_new_dir"),
        "copy_file": os.path.join(test_dir, "aegis_copied_file.txt"),
        "moved_file": os.path.join(test_dir, "aegis_new_dir", "aegis_moved_file.txt"),
    }

    with open(paths["dummy_text"], "w", encoding="utf-8") as fh:
        fh.write(
            "This is a test file for AEGIS capabilities.\n"
            "It contains multiple lines for searching.\n"
            "AEGIS can find content within this file.\n"
        )

    with open(paths["dummy_doc"], "w", encoding="utf-8") as fh:
        fh.write(
            "This is a sample document to test summarization.\n"
            "AEGIS should be able to summarize this text effectively.\n"
        )

    return paths


def cleanup_test_env(test_dir: str) -> None:
    if os.path.exists(test_dir):
        shutil.rmtree(test_dir, ignore_errors=True)


def run_tests(paths: Dict[str, str], headers: Dict[str, str]) -> int:
    RESULTS.clear()
    # 1. Chat agent
    ok, code, data = make_request("POST", "chat", headers, json={"message": "What is AEGIS?"})
    assert_ok("chat", ok, code, data)

    # 2. Browse & preview
    ok, code, data = make_request("GET", "browse", headers, params={"path": paths["test_dir"]})
    assert_ok("browse", ok, code, data)

    ok, code, data = make_request("GET", "preview", headers, params={"path": paths["dummy_text"]})
    assert_ok("preview", ok, code, data)

    # 3. Create file, create folder, delete file
    ok, code, data = make_request(
        "POST",
        "fileop/create-file",
        headers,
        json={"path": paths["new_file"], "content": "AEGIS capability test file."},
    )
    assert_ok("fileop/create-file", ok, code, data)

    ok, code, data = make_request(
        "POST",
        "fileop/create-folder",
        headers,
        json={"path": paths["new_dir"]},
    )
    assert_ok("fileop/create-folder", ok, code, data)

    ok, code, data = make_request(
        "POST",
        "fileop/delete",
        headers,
        json={"path": paths["new_file"], "confirmed": True},
    )
    assert_ok("fileop/delete", ok, code, data)

    # 4. Copy & move
    ok, code, data = make_request(
        "POST",
        "fileop/copy",
        headers,
        json={"source": paths["dummy_text"], "destination": paths["copy_file"]},
    )
    assert_ok("fileop/copy", ok, code, data)

    ok, code, data = make_request(
        "POST",
        "fileop/move",
        headers,
        json={"source": paths["copy_file"], "destination": paths["moved_file"]},
    )
    assert_ok("fileop/move", ok, code, data)

    # 5. Trash & restore
    ok, code, data = make_request(
        "POST",
        "fileop/trash",
        headers,
        json={"path": paths["moved_file"]},
    )
    assert_ok("fileop/trash", ok, code, data)

    ok, code, data = make_request(
        "POST",
        "fileop/restore",
        headers,
        json={"path": paths["moved_file"]},
    )
    assert_ok("fileop/restore", ok, code, data)

    # 6. Search capabilities
    ok, code, data = make_request(
        "POST",
        "search/content",
        headers,
        json={"query": "test file", "include": "*.txt", "path": paths["test_dir"]},
    )
    assert_ok("search/content", ok, code, data)

    ok, code, data = make_request("GET", "index/search", headers, params={"query": "AEGIS"})
    assert_ok("index/search", ok, code, data)

    # 7. Document summarization
    ok, code, data = make_request(
        "POST",
        "summarize_document",
        headers,
        json={"path": paths["dummy_doc"]},
    )
    assert_ok("summarize_document", ok, code, data)

    # 8. OCR — only run when caller supplies a real image file (never create a 0-byte dummy)
    test_image = os.environ.get("AEGIS_TEST_IMAGE", "").strip()
    if test_image and os.path.isfile(test_image) and os.path.getsize(test_image) > 0:
        ok, code, data = make_request(
            "POST",
            "ocr_image",
            headers,
            json={"path": test_image},
        )
        assert_ok("ocr_image", ok, code, data)
    else:
        record(
            "ocr_image",
            "SKIP",
            "Set AEGIS_TEST_IMAGE to a valid non-empty image file to test OCR",
        )

    passed = sum(1 for _, st, _ in RESULTS if st == "PASS")
    failed = sum(1 for _, st, _ in RESULTS if st == "FAIL")
    skipped = sum(1 for _, st, _ in RESULTS if st == "SKIP")
    print(f"\nSummary: {passed} passed, {failed} failed, {skipped} skipped")
    return 0 if failed == 0 else 1


def main() -> int:
    token = resolve_api_token()
    if not token:
        print(
            "Warning: no AEGIS_API_TOKEN found in environment or backend/config.yaml; "
            "auth-enabled servers will return HTTP 401.",
            file=sys.stderr,
        )
    headers = build_headers(token)
    paths = create_test_env()
    try:
        return run_tests(paths, headers)
    finally:
        cleanup_test_env(paths["test_dir"])


if __name__ == "__main__":
    sys.exit(main())
