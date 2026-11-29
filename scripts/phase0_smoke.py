from __future__ import annotations

import argparse
import os

import httpx

from lifeops.config import Settings


DRAFT_PAYLOAD = {
    "contract_id": "contract-demo-broadband-001",
    "plan_id": "BB-100-12M",
    "catalog_version": "demo-v1",
    "total_minor": 660000,
    "currency": "INR",
    "idempotency_key": "script-smoke-draft-001",
    "reason_code": "PHASE0_SMOKE",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 live sandbox smoke check")
    parser.add_argument("--base-url", default=None)
    args = parser.parse_args()

    settings = Settings.from_env()
    base = (args.base_url or settings.sandbox_base_url).rstrip("/")
    token = settings.sandbox_service_token
    if not token:
        print("No sandbox service token is configured. Run init-demo first.")
        return 2

    with httpx.Client(timeout=5.0, follow_redirects=False, trust_env=False) as client:
        health = client.get(f"{base}/health")
        health.raise_for_status()

        created = client.post(
            f"{base}/drafts",
            json=DRAFT_PAYLOAD,
            headers={"X-Sandbox-Token": token},
        )
        created.raise_for_status()
        draft = created.json()

        readback = client.get(f"{base}/drafts/{draft['draft_id']}")
        readback.raise_for_status()

    assert readback.json() == draft
    print(f"Sandbox health: {health.json()['status']}")
    print(f"Draft created/reused: {draft['draft_id']}")
    print(f"Independent HTTP readback matched persisted draft: {readback.status_code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
