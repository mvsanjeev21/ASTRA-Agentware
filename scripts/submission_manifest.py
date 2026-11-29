from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Iterable

from lifeops.config import REPO_ROOT
from lifeops.timeutil import utc_now_iso

MANIFEST_SCHEMA = "submission-manifest-v1"
OUTPUT = REPO_ROOT / "tests" / "phase5_results" / "submission_manifest.json"

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "build",
        "dist",
        "runtime",
        "traces",
    }
)
EXCLUDED_FILE_NAMES = frozenset({".env", ".DS_Store"})
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".log", ".pid"})


def _excluded(path: Path, relative: Path) -> bool:
    if path == OUTPUT:
        return True
    if any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
        return True
    if path.name in EXCLUDED_FILE_NAMES:
        return True
    if path.name.startswith(".env.") and path.name != ".env.example":
        return True
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def _candidate_files() -> Iterable[Path]:
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT)
        if not _excluded(path, relative):
            yield path


def build_manifest() -> dict[str, object]:
    files: list[dict[str, object]] = []
    total_bytes = 0
    for path in sorted(_candidate_files(), key=lambda item: str(item.relative_to(REPO_ROOT))):
        data = path.read_bytes()
        relative = path.relative_to(REPO_ROOT).as_posix()
        files.append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        total_bytes += len(data)

    return {
        "schema_version": MANIFEST_SCHEMA,
        "generated_at_utc": utc_now_iso(),
        "repo_root_hint": "local workspace only",
        "python": os.sys.version.split()[0],
        "file_count": len(files),
        "total_bytes": total_bytes,
        "files": files,
        "exclusions": sorted(EXCLUDED_DIRS | EXCLUDED_FILE_NAMES | EXCLUDED_SUFFIXES)
        + [".env.* except .env.example"],
        "warning": (
            "This is a local integrity manifest, not proof of a git commit, clean clone, "
            "Trap Pack run, video, registration check, or submission."
        ),
    }


def main() -> int:
    manifest = build_manifest()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Manifest: {OUTPUT.relative_to(REPO_ROOT).as_posix()}")
    print(f"Files: {manifest['file_count']}  Bytes: {manifest['total_bytes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
