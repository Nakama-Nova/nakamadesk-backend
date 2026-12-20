"""A shopper attaches pictures to a custom-order request; only staff see them."""

import io
import random

import pytest
from PIL import Image

from app.core import ratelimit
from app.core.config import settings
from app.models.order import Order
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


@pytest.fixture(autouse=True)
def open_door(monkeypatch, tmp_path):
    ratelimit.reset()
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 200)
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_BUCKET", "")
    yield
    ratelimit.reset()


def png():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "brown").save(out, "PNG")
    return out.getvalue()


def send(client, number, phone, data=None, kind="image/png"):
    return client.post(
        f"/public/orders/{number}/photos",
        data={"phone": phone},
        files={"file": ("sketch.png", data or png(), kind)},
    )


def test_pictures_are_kept_for_staff_and_nobody_else(client, db):
    phone = "9" + "".join(random.choice("0123456789") for _ in range(9))
    number = client.post(
        "/public/enquiry",
        json={
            "name": "Asha Rao",
            "phone": phone,
            "what": "Door",
            "description": "A carved door",
        },
    ).json()["order_number"]

    assert send(client, number, "9000000000").status_code == 404  # not their phone
    assert send(client, number, phone, b"not a picture").status_code == 400
    for n in (1, 2, 3, 4, 5):
        got = send(client, number, phone)
        assert got.status_code == 201, got.text
        assert got.json() == {"photos": n}
    assert send(client, number, phone).status_code == 409  # five is the most

    order = db.query(Order).filter(Order.order_number == number).one()
    assert order.custom_specs["photos"] == 5

    act_as(make_user(db, "worker"))
    assert client.get(f"/orders/{order.id}/photos/1").status_code == 403
    act_as(make_user(db, "owner"))
    seen = client.get(f"/orders/{order.id}/photos/1")
    assert seen.status_code == 200 and seen.content[:2] == b"\xff\xd8"  # a JPEG
    assert client.get(f"/orders/{order.id}/photos/6").status_code == 404
    assert client.get(f"/media/private/enquiries/{order.id}/1.jpg").status_code == 404
