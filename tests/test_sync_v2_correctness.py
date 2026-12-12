from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient


def test_sync_invalid_action(auth_client: TestClient):
    """Test that invalid action strings are rejected by schema (Pydantic)."""
    payload = {
        "operations": [
            {
                "id": str(uuid4()),
                "entity": "sale",
                "action": "invalid_action",
                "payload": {
                    "id": str(uuid4()),
                    "items": [],
                    "total_amount": 0.0,
                    "payment_method": "cash",
                },
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }
    resp = auth_client.post("/sync/push", json=payload)
    # Pydantic validation error (422) is expected
    assert resp.status_code == 422
