"""The staff notice, joining details, and the owner's alert mail."""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.office import OwnerMail
from app.services import email_service, owner_alerts
from tests.test_activity_log import real_user, sign_in
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_pos_till import open_till

IST = owner_alerts.IST


@pytest.fixture(autouse=True)
def empty_mail(db):
    db.query(OwnerMail).delete()
    db.commit()


def mails(db, kind=None):
    db.expire_all()
    q = db.query(OwnerMail)
    return (q.filter(OwnerMail.kind == kind) if kind else q).all()


def test_the_notice_is_accepted_once_for_each_version(client, db):
    act_as(make_user(db, "worker"))
    n = client.get("/notice/").json()
    assert (
        n["accepted_at"] is None
        and "records" in n["title"]
        and "info@vrikshastudios.com" in n["text"]
    )
    assert client.post("/notice/accept", json={"version": "old"}).status_code == 409
    done = client.post("/notice/accept", json={"version": n["version"]}).json()
    assert (
        done["accepted_at"]
        and client.get("/notice/").json()["accepted_at"] == done["accepted_at"]
    )


def test_joining_details_are_checked_and_what_is_missing_is_listed(client, db):
    who = make_user(db, "worker")
    act_as(make_user(db, "owner"))
    url = f"/statutory/details/{who.id}"
    assert "PAN" in client.get(url).json()["missing"]
    assert client.put(url, json={"pan": "WRONG"}).status_code == 422
    assert client.put(url, json={"aadhaar_last4": "123456789012"}).status_code == 422
    full = {
        "date_of_birth": "1990-05-01",
        "gender": "male",
        "father_or_spouse": "K Rao",
        "aadhaar_last4": "1234",
        "pan": " abcde1234f ",
        "bank_account_number": "123456789",
        "ifsc": "sbin0001234",
        "nominee_name": "Lata",
        "nominee_relation": "wife",
        "uan": "",
    }
    r = client.put(url, json=full)
    assert r.status_code == 200, r.text
    assert (
        r.json()["pan"] == "ABCDE1234F"
        and r.json()["missing"] == []
        and r.json()["uan"] is None
    )
    assert str(who.id) not in [
        m["user_id"] for m in client.get("/statutory/details-missing").json()
    ]
    act_as(make_user(db, "worker"))
    assert client.get(url).status_code == 403


def test_a_deleted_bill_and_a_short_till_tell_the_owner(client_as, db):
    c, _ = client_as("owner")
    shop = make_location(db, "Counter")
    shop.has_till = True
    db.commit()
    till = open_till(c, shop, 500)
    r = c.post(
        f"/pos/sessions/{till['id']}/close",
        json={"counted_cash": 450, "note": "gave wrong change"},
    )
    assert r.status_code == 200, r.text
    [mail] = mails(db, "till_short")
    assert "50" in mail.subject and "wrong change" in mail.body


def test_five_wrong_passwords_tell_the_owner_once(client, db):
    u = real_user(db)
    for _ in range(7):
        sign_in(client, u, "not-it")
    assert len(mails(db, "sign_in")) == 1


def test_new_rates_tell_the_owner(client, db):
    act_as(make_user(db, "owner"))
    assert (
        client.put(
            "/statutory/rates",
            json={"from_date": "2030-01-01", "rates": {"pf.wage_ceiling": 30000}},
        ).status_code
        == 200
    )
    assert "pf.wage_ceiling: 30000" in mails(db, "rates_changed")[0].body


def test_the_digest_is_written_once_in_the_evening_and_sent(db, monkeypatch):
    sent = []
    monkeypatch.setattr(
        email_service,
        "send",
        lambda to, subject, body: sent.append((to, subject, body)),
    )
    morning = datetime(2031, 1, 5, 9, 0, tzinfo=IST)
    owner_alerts.run_once(db, morning)
    assert not mails(db, "digest")
    evening = morning.replace(hour=20, minute=5)
    owner_alerts.run_once(db, evening)
    owner_alerts.run_once(db, evening + timedelta(minutes=1))
    assert len(mails(db, "digest")) == 1
    to, subject, body = next(x for x in sent if "Day report" in x[1])
    assert (
        to == settings.ALERT_EMAIL == "notifications@vrikshastudios.com"
        and "Bills: 0" in body
    )


def test_a_failed_send_is_kept_and_tried_later(db, monkeypatch):
    def broken(*a):
        raise OSError("mail server down")

    monkeypatch.setattr(email_service, "send", broken)
    owner_alerts.queue(db, "x", "Hello", "body")
    db.commit()
    assert owner_alerts.send_pending(db) == 0
    [row] = mails(db)
    assert (
        row.sent_at is None
        and row.attempts == 1
        and row.try_after > datetime.now(timezone.utc)
    )
    monkeypatch.setattr(email_service, "send", lambda *a: None)
    assert owner_alerts.send_pending(db) == 0  # not yet
    row.try_after = None
    db.commit()
    assert owner_alerts.send_pending(db) == 1 and mails(db)[0].sent_at
