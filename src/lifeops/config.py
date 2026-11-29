from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = REPO_ROOT / ".env"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
SECRET_KEYS = ("SANDBOX_SERVICE_TOKEN", "OPERATOR_TOKEN")


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def load_env_file(path: Path = ENV_PATH) -> None:
    """Load missing values from a local .env without overriding process env."""
    for key, value in _parse_env_file(path).items():
        os.environ.setdefault(key, value)


def ensure_env_file_with_tokens(path: Path = ENV_PATH) -> Path:
    """Create or update a gitignored .env with generated local service tokens."""
    existing = _parse_env_file(path)
    template = _parse_env_file(ENV_EXAMPLE_PATH)

    merged = dict(template)
    merged.update(existing)

    generated = False
    for key in SECRET_KEYS:
        if not merged.get(key):
            merged[key] = secrets.token_urlsafe(32)
            generated = True

    lines = [f"{key}={merged[key]}" for key in template] + [
        f"{key}={merged[key]}" for key in merged if key not in template
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _as_csv(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _resolve_path(value: str | None, default: str) -> Path:
    path = Path(value or default)
    return path if path.is_absolute() else REPO_ROOT / path


@dataclass(frozen=True)
class Settings:
    mode: str
    llm_provider: str
    llm_base_url: str | None
    llm_model: str
    llm_api_key: str | None
    llm_allowed_hosts: tuple[str, ...]
    llm_timeout_seconds: int
    llm_max_output_tokens: int
    max_text_chars: int
    sandbox_base_url: str
    sandbox_service_token: str | None
    operator_token: str | None
    db_path: Path
    sandbox_db_path: Path
    inbox_dir: Path
    timezone: str
    min_savings_minor: int
    max_steps: int
    max_tool_calls: int
    max_model_calls: int
    run_timeout_seconds: int
    approval_ttl_seconds: int
    test_faults: bool

    @classmethod
    def from_env(cls) -> "Settings":
        load_env_file()
        return cls(
            mode=os.getenv("LIFEOPS_MODE", "keyless"),
            llm_provider=os.getenv("LLM_PROVIDER", "none"),
            llm_base_url=os.getenv("LLM_BASE_URL") or None,
            llm_model=os.getenv("LLM_MODEL", ""),
            llm_api_key=os.getenv("LLM_API_KEY") or None,
            llm_allowed_hosts=_as_csv("LLM_ALLOWED_HOSTS"),
            llm_timeout_seconds=_as_int("LLM_TIMEOUT_SECONDS", 15),
            llm_max_output_tokens=_as_int("LLM_MAX_OUTPUT_TOKENS", 1200),
            max_text_chars=_as_int("MAX_TEXT_CHARS", 200000),
            sandbox_base_url=os.getenv("SANDBOX_BASE_URL", "http://127.0.0.1:8001"),
            sandbox_service_token=os.getenv("SANDBOX_SERVICE_TOKEN") or None,
            operator_token=os.getenv("OPERATOR_TOKEN") or None,
            db_path=_resolve_path(os.getenv("DB_PATH"), "runtime/lifeops.db"),
            sandbox_db_path=_resolve_path(os.getenv("SANDBOX_DB_PATH"), "runtime/provider.db"),
            inbox_dir=_resolve_path(os.getenv("INBOX_DIR"), "runtime/inbox"),
            timezone=os.getenv("TIMEZONE", "Asia/Kolkata"),
            min_savings_minor=_as_int("MIN_SAVINGS_MINOR", 10000),
            max_steps=_as_int("MAX_STEPS", 30),
            max_tool_calls=_as_int("MAX_TOOL_CALLS", 12),
            max_model_calls=_as_int("MAX_MODEL_CALLS", 2),
            run_timeout_seconds=_as_int("RUN_TIMEOUT_SECONDS", 90),
            approval_ttl_seconds=_as_int("APPROVAL_TTL_SECONDS", 300),
            test_faults=_as_bool(os.getenv("TEST_FAULTS"), False),
        )

    def ensure_runtime_dirs(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.sandbox_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.inbox_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """FastAPI dependency; intentionally uncached so tests can inject env values."""
    return Settings.from_env()
