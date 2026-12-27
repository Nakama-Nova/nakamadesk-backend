"""Tests for request ID correlation, /ready probe, and 9 PM IST owner digest scheduler."""

from datetime import datetime, timezone
from unittest.mock import patch

from app.services import owner_digest_service


def test_request_id_header_and_ready_probe(client):
    r1 = client.get("/")
    assert r1.status_code == 200
    assert r1.headers.get("X-Request-ID")

    r2 = client.get("/", headers={"X-Request-ID": "trace-abc-123"})
    assert r2.headers.get("X-Request-ID") == "trace-abc-123"

    r_ready = client.get("/ready")
    assert r_ready.status_code == 200
    assert r_ready.json() == {"status": "ready", "db": "ok"}


def test_run_digest_if_due_is_idempotent_per_ist_day(db):
    # 20:00 IST == 14:30 UTC -> before 21:00 IST
    before = datetime(2026, 12, 27, 14, 30, tzinfo=timezone.utc)
    res_before = owner_digest_service.run_digest_if_due(db, now_utc=before)
    assert res_before == {"ran": False, "reason": "before_21_ist"}

    # 21:15 IST == 15:45 UTC -> sends once, then skips second run same day
    after = datetime(2026, 12, 27, 15, 45, tzinfo=timezone.utc)
    with patch.object(
        owner_digest_service,
        "send_owner_whatsapp_digest",
        return_value={"sent": True, "to": "919876543210", "message": "ok"},
    ) as mock_send:
        res1 = owner_digest_service.run_digest_if_due(db, now_utc=after)
        assert res1["ran"] is True
        assert mock_send.call_count == 1

        res2 = owner_digest_service.run_digest_if_due(db, now_utc=after)
        assert res2 == {"ran": False, "reason": "already_sent_today"}
        assert mock_send.call_count == 1
