"""Workshop progress photos uploaded by staff and shown on customer /track."""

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
    Image.new("RGB", (40, 30), "saddlebrown").save(out, "PNG")
    return out.getvalue()


def test_progress_photos_upload_track_and_delete(client, db):
    phone = "9" + "".join(random.choice("0123456789") for _ in range(9))
    number = client.post(
        "/public/enquiry",
        json={
            "name": "Ravi Kumar",
            "phone": phone,
            "what": "Temple Door",
            "description": "Teak carved door",
        },
    ).json()["order_number"]
    order = db.query(Order).filter(Order.order_number == number).one()

    # Worker without sales:order:update cannot upload
    act_as(make_user(db, "worker"))
    denied = client.post(
        f"/orders/{order.id}/progress-photos",
        data={"stage": "rough_carving", "note": "Frame cut"},
        files={"file": ("stage.png", png(), "image/png")},
    )
    assert denied.status_code == 403

    # Owner can upload
    act_as(make_user(db, "owner"))
    bad = client.post(
        f"/orders/{order.id}/progress-photos",
        data={"stage": "rough_carving"},
        files={"file": ("bad.png", b"not an image", "image/png")},
    )
    assert bad.status_code == 400

    uploaded = client.post(
        f"/orders/{order.id}/progress-photos",
        data={"stage": "rough_carving", "note": "Lot #4 teak selected and rough cut"},
        files={"file": ("stage.png", png(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    photo = uploaded.json()
    assert photo["stage"] == "rough_carving"
    assert photo["note"] == "Lot #4 teak selected and rough cut"

    # Staff list and image view
    listed = client.get(f"/orders/{order.id}/progress-photos")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    staff_img = client.get(f"/orders/{order.id}/progress-photos/{photo['id']}/image")
    assert staff_img.status_code == 200 and staff_img.content[:2] == b"\xff\xd8"

    # Public tracking returns progress_photos and serves image only for matching phone
    tracked = client.get(f"/public/orders/{number}", params={"phone": phone})
    assert tracked.status_code == 200, tracked.text
    photos = tracked.json()["progress_photos"]
    assert len(photos) == 1
    assert photos[0]["stage"] == "rough_carving"
    assert photos[0]["url"] == f"/public/orders/{number}/progress-photos/{photo['id']}"

    pub_ok = client.get(photos[0]["url"], params={"phone": phone})
    assert pub_ok.status_code == 200 and pub_ok.content[:2] == b"\xff\xd8"

    pub_wrong = client.get(photos[0]["url"], params={"phone": "9000000000"})
    assert pub_wrong.status_code == 404

    assert (
        client.get(
            f"/media/private/order-progress/{order.id}/{photo['id']}.jpg"
        ).status_code
        == 404
    )

    # Delete removes from DB and public tracking
    deleted = client.delete(f"/orders/{order.id}/progress-photos/{photo['id']}")
    assert deleted.status_code == 204
    tracked_after = client.get(f"/public/orders/{number}", params={"phone": phone})
    assert tracked_after.status_code == 200
    assert tracked_after.json()["progress_photos"] == []
