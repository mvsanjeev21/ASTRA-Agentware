from __future__ import annotations

import json

from fastapi.testclient import TestClient

from lifeops.api import app
from lifeops.migrations import init_agent_db


def test_backend_health_reports_state_without_secrets(local_env):
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "lifeops"
    assert body["mode"] == "keyless"
    assert body["schema_version"] == "phase3-v1"
    assert body["sandbox"]["available"] is False
    assert local_env.service_token not in json.dumps(body)
    assert "test-operator-token" not in json.dumps(body)


def test_backend_health_sees_initialized_database(local_env):
    init_agent_db(local_env.agent_db)
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json()["database"]["available"] is True
