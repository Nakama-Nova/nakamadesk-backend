"""Tests for public /downloads, auditor CSV exports, and budget overrun approval."""

from datetime import date
from decimal import Decimal

from app.core.config import settings
from app.schemas.budgets import BudgetIn
from app.services import budget_service, release_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def test_public_downloads_and_redirect(client, monkeypatch):
    monkeypatch.setattr(settings, "GITHUB_RELEASES_REPO", "Nakama-Nova/nakama-desktop")
    monkeypatch.setattr(
        settings, "GITHUB_MOBILE_RELEASES_REPO", "Nakama-Nova/vriksha-mobile"
    )
    monkeypatch.setattr(
        release_service,
        "latest",
        lambda: {
            "version": "4.0.0",
            "notes": "Registers & POs",
            "installer_name": "VrikshaStudiosDesk-Setup-4.0.0.exe",
            "size": 52428800,
            "sha256": "abc123",
            "asset_id": 101,
        },
    )
    monkeypatch.setattr(
        release_service,
        "latest_mobile",
        lambda: {
            "version": "1.2.0",
            "notes": "Progress photos",
            "installer_name": "VrikshaCapture-1.2.0.apk",
            "size": 24117248,
            "sha256": "def456",
            "asset_id": 202,
        },
    )
    monkeypatch.setattr(
        release_service,
        "installer_address",
        lambda asset_id, repo=None: f"https://example.com/asset/{asset_id}",
    )

    res = client.get("/public/downloads")
    assert res.status_code == 200
    body = res.json()
    assert body["desktop"]["version"] == "4.0.0"
    assert body["desktop"]["download_url"] == "/public/downloads/desktop/4.0.0"
    assert body["mobile"]["version"] == "1.2.0"

    dl = client.get("/public/downloads/desktop/4.0.0", follow_redirects=False)
    assert dl.status_code == 302
    assert dl.headers["location"] == "https://example.com/asset/101"

    assert client.get("/public/downloads/desktop/9.9.9").status_code == 404
    assert client.get("/public/downloads/mac/4.0.0").status_code == 404


def test_auditor_trial_balance_csv_and_budget_overrun(client, db):
    owner = make_user(db, "owner")
    act_as(owner)

    tb = client.get("/finance/export/trial-balance")
    assert tb.status_code == 200
    assert "Account Code,Account Name" in tb.text

    b = budget_service.set_budget(
        db,
        BudgetIn(
            category="raw_materials",
            period="month",
            starts_on=date.today().replace(day=1),
            amount=Decimal("10000.00"),
        ),
        owner.id,
    )
    approved = client.post(
        f"/budgets/{b.id}/approve-overrun", params={"extra_amount": 2500}
    )
    assert approved.status_code == 200
    assert Decimal(str(approved.json()["amount"])) == Decimal("12500.00")
