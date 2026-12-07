"""Demolition agreements: draft, rewrite, owner approval with a signature, signed copy."""

import io

import pytest
from PIL import Image

from app.core.config import settings
from app.services.labour_service import today
from tests.test_demolition import building, post
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401


@pytest.fixture(autouse=True)
def media_here(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path / "media"))


def png(colour="black"):
    out = io.BytesIO()
    Image.new("RGB", (300, 100), colour).save(out, "PNG")
    return out.getvalue()


def sign(c, data=None):
    r = c.put(
        "/demolition/my-signature",
        files={"file": ("s.png", data or png(), "image/png")},
    )
    assert r.status_code == 204, r.text


def private(c, db, **over):
    return building(
        c,
        make_location(db, "Yard"),
        client_kind="private",
        client_name="G Murali Krishna",
        agreed_amount="3300000",
        **over,
    )


def start(c, b):
    r = post(c, b, "agreements")
    assert r.status_code == 201, r.text
    return r.json()


def act(c, a, what, **body):
    return c.post(f"/demolition/agreements/{a['id']}/{what}", json=body or None)


def test_the_template_is_filled_and_can_be_rewritten(client_as, db):
    c, _ = client_as("owner")
    b = private(c, db)
    paid = post(c, b, "payments", paid_on=str(today()), amount="190000")
    assert paid.status_code == 201
    a = start(c, b)
    assert a["status"] == "draft" and a["number"] == f"AGR-{b['code']}-1"
    for text in ("G Murali Krishna", "Rs. 33,00,000.00", "Balance: Rs. 31,10,000.00"):
        assert text in a["body"]
    body = {"title": "Our deal", "body": "Rewritten <b> & ₹ 100 " * 3}
    url = f"/demolition/agreements/{a['id']}"
    r = c.put(url, json={**body, "revision": 1})
    assert r.status_code == 200 and r.json()["revision"] == 2, r.text
    assert c.put(url, json={**body, "revision": 1}).status_code == 409
    pdf = c.get(f"{url}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert post(c, b, "agreements").status_code == 409  # one live agreement
    assert c.delete(f"/demolition/buildings/{b['id']}").status_code == 409


def test_government_work_gets_no_agreement(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    assert post(c, b, "agreements").status_code == 409


def test_approval_needs_the_signature_and_the_wording_that_was_read(client_as, db):
    c, _ = client_as("owner")
    a = start(c, private(c, db))
    url = f"/demolition/agreements/{a['id']}"
    assert act(c, a, "submit").status_code == 200
    assert c.get("/demolition/my-signature").status_code == 404
    assert act(c, a, "approve", revision=1).status_code == 409  # no signature
    sign(c)
    assert c.get("/demolition/my-signature").content.startswith(b"\x89PNG")
    assert act(c, a, "approve", revision=9).status_code == 409
    r = act(c, a, "approve", revision=1)
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    locked = {"title": "Changed", "body": "x" * 30, "revision": 1}
    assert c.put(url, json=locked).status_code == 409
    assert c.delete(url).status_code == 409
    sign(c, png("blue"))  # a new signature leaves the approved letter alone
    assert c.get(f"{url}/pdf").status_code == 200

    def upload(data):
        return c.post(
            f"{url}/signed-copy",
            data={"signed_on": str(today())},
            files={"file": ("x.pdf", data, "application/pdf")},
        )

    assert upload(b"not a pdf").status_code == 400
    r = upload(b"%PDF-1.4 signed")
    assert r.status_code == 201 and r.json()["status"] == "signed", r.text
    assert c.get(f"{url}/signed-copy/0").content == b"%PDF-1.4 signed"
    assert act(c, a, "reopen").status_code == 409
    r = act(c, a, "cancel", reason="deal fell through")
    assert r.json()["status"] == "cancelled", r.text
    assert c.get(f"{url}/pdf").status_code == 200


def test_a_drafter_cannot_approve_and_hears_the_answer(client, db):
    owner = make_user(db, "owner")
    act_as(owner)
    b = private(client, db)
    drafter = make_user(db, "manager")
    name = f"demo{drafter.id.hex[:8]}"
    policy = client.post(
        "/iam/policies",
        json={
            "name": name,
            "document": {
                "version": 1,
                "statements": [
                    {
                        "effect": "Allow",
                        "actions": [
                            "demolition:building:read",
                            "demolition:building:write",
                        ],
                        "resources": ["*"],
                    }
                ],
            },
        },
    )
    assert policy.status_code < 300, policy.text
    role = client.post(
        "/iam/roles",
        json={"label": name, "policy_ids": [policy.json()["id"]]},
    )
    assert role.status_code < 300, role.text
    given = client.put(f"/iam/users/{drafter.id}/roles", json=[{"role_key": name}])
    assert given.status_code < 300, given.text

    act_as(drafter)
    a = start(client, b)
    sign(client)
    assert act(client, a, "submit").status_code == 200
    assert act(client, a, "approve", revision=1).status_code == 403
    words = {"title": "Sneaky", "body": "x" * 30, "revision": 1}
    assert (
        client.put(f"/demolition/agreements/{a['id']}", json=words).status_code == 409
    )

    since = {"since": "2000-01-01T00:00:00Z"}

    def heard():
        r = client.get("/notifications", params=since)
        assert r.status_code == 200, r.text
        body = r.json()
        return [e["id"] for e in (body if isinstance(body, list) else body["items"])]

    act_as(owner)
    waiting = client.get("/demolition/agreements?status=pending").json()
    assert a["id"] in [x["id"] for x in waiting]
    assert f"agreement:{a['id']}:1:pending" in heard()
    assert act(client, a, "send-back", reason="add the deadline").status_code == 200
    act_as(drafter)
    assert f"agreement:{a['id']}:2:returned" in heard()


def test_a_worker_has_no_signature_or_agreements(client, db):
    act_as(make_user(db, "worker"))
    assert client.get("/demolition/my-signature").status_code == 403
    assert client.get("/demolition/agreements").status_code == 403
