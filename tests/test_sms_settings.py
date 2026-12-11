"""The owner's SMS settings: the key stays secret, and codes go to their gateway."""

import io

import pytest

from app.core import ratelimit
from app.models.sms_gateway import SmsGateway
from app.services import sms_gateway_service
from tests.test_phone_verification import ask, new_account, new_phone

URL = "https://sms.example.com/send?apikey={key}&to={phone}&text={message}&tid={template_id}"
GOOD = {
    "api_url": URL,
    "api_secret": "s3cr3t&key",
    "template_id": "1107000000000000001",
    "otp_template": "{code} is your Vriksha code",
    "enabled": True,
}


@pytest.fixture(autouse=True)
def clean(db):
    yield
    db.query(SmsGateway).delete()
    db.commit()


def test_the_key_is_saved_but_never_sent_back(auth_client, db):
    r = auth_client.put("/sms/settings", json=GOOD)
    assert r.status_code == 200, r.text
    assert r.json()["has_api_key"] and "s3cr3t" not in r.text
    assert "s3cr3t" not in db.get(SmsGateway, 1).api_secret_enc
    # a later save without a key keeps it
    again = auth_client.put("/sms/settings", json={"sender_id": "VRKSHA"})
    assert again.json()["has_api_key"] and again.json()["enabled"]


@pytest.mark.parametrize(
    "bad",
    [
        {"api_url": URL.replace("https", "http")},
        {"api_url": URL.replace("{key}", "pasted-key")},
        {"otp_template": "your code"},
        {"api_secret": ""},  # switched on with no key at all
    ],
)
def test_settings_that_cannot_work_are_refused(auth_client, bad):
    assert auth_client.put("/sms/settings", json={**GOOD, **bad}).status_code == 422
    assert auth_client.get("/sms/settings").json()["enabled"] is False


def test_only_the_owner_may_see_or_change_them(sales_client):
    assert sales_client.get("/sms/settings").status_code == 403
    assert sales_client.put("/sms/settings", json=GOOD).status_code == 403


def test_a_test_message_goes_to_the_saved_gateway(auth_client, monkeypatch):
    asked = []

    def fake(url, timeout):
        asked.append(url)
        return io.BytesIO(b"queued for s3cr3t&key")

    monkeypatch.setattr(sms_gateway_service.urllib.request, "urlopen", fake)
    auth_client.put("/sms/settings", json=GOOD)
    r = auth_client.post("/sms/test", json={"phone": "98765 43210"})
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == "queued for ***"
    assert asked == [
        "https://sms.example.com/send?apikey=s3cr3t%26key&to=919876543210"
        "&text=123456%20is%20your%20Vriksha%20code&tid=1107000000000000001"
    ]


def test_a_gateway_failure_does_not_show_the_key(auth_client, monkeypatch):
    def boom(url, timeout):
        raise OSError(url)

    monkeypatch.setattr(sms_gateway_service.urllib.request, "urlopen", boom)
    auth_client.put("/sms/settings", json=GOOD)
    r = auth_client.post("/sms/test", json={"phone": "9876543210"})
    assert r.status_code == 502
    assert "s3cr3t" not in r.text


def test_a_shoppers_code_goes_through_the_owners_gateway(
    auth_client, client, db, monkeypatch
):
    asked = []

    def fake(url, timeout):
        asked.append(url)
        return io.BytesIO(b"ok")

    monkeypatch.setattr(sms_gateway_service.urllib.request, "urlopen", fake)
    auth_client.put("/sms/settings", json=GOOD)
    ratelimit.reset()
    r = ask(client, new_account(db), new_phone())
    assert r.status_code == 202, r.text
    assert len(asked) == 1 and "is%20your%20Vriksha%20code" in asked[0]
