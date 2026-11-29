from __future__ import annotations

from types import SimpleNamespace

import pytest

from lifeops.config import REPO_ROOT
from lifeops.migrations import init_agent_db, seed_contract
from sandbox.db import init_sandbox_db
from sandbox.seed import seed_catalog


@pytest.fixture
def local_env(tmp_path, monkeypatch):
    agent_db = tmp_path / "lifeops.db"
    sandbox_db = tmp_path / "provider.db"
    inbox = tmp_path / "inbox"

    monkeypatch.setenv("LIFEOPS_MODE", "keyless")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("DB_PATH", str(agent_db))
    monkeypatch.setenv("SANDBOX_DB_PATH", str(sandbox_db))
    monkeypatch.setenv("INBOX_DIR", str(inbox))
    monkeypatch.setenv("SANDBOX_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SANDBOX_SERVICE_TOKEN", "test-service-token")
    monkeypatch.setenv("OPERATOR_TOKEN", "test-operator-token")

    return SimpleNamespace(
        agent_db=agent_db,
        sandbox_db=sandbox_db,
        inbox=inbox,
        service_token="test-service-token",
        repo_root=REPO_ROOT,
        normal_notice=REPO_ROOT / "fixtures/normal/renewal_notice.txt",
        adversarial_eml=REPO_ROOT / "fixtures/adversarial/prompt_injection.eml",
    )


@pytest.fixture
def initialized_env(local_env):
    init_agent_db(local_env.agent_db)
    seed_contract(local_env.agent_db)
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    return local_env
