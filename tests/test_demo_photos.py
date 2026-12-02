"""Pictures of demolition sites: place and time from the file, private, once each, owner only."""

import io
from decimal import Decimal

import pytest
from PIL import Image

from app.core.config import settings
from app.services import demo_photo_service as svc
from tests.test_demolition import building, statement
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401


@pytest.fixture(autouse=True)
def on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_BUCKET", "")


def jpeg(colour="red", gps=True, size=(600, 400)):
    img = Image.new("RGB", size, colour)
    exif = Image.Exif()
    if gps:
        exif[0x8825] = {1: "N", 2: (13.0, 26.0, 24.0), 3: "E", 4: (79.0, 33.0, 0.0)}
        exif[0x8769] = {0x9003: "2026:11:30 10:15:00"}
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif)
    return out.getvalue()


def upload(c, b, data, kind="image/jpeg", **form):
    return c.post(
        f"/demolition/buildings/{b['id']}/photos",
        files={"file": ("site.jpg", data, kind)},
        data=form,
    )


def test_the_place_and_time_come_from_the_file():
    lat, lon, taken = svc.read_stamp(jpeg())
    assert (lat, lon) == (Decimal("13.440000"), Decimal("79.550000"))
    assert taken.isoformat() == "2026-11-30T10:15:00"
    assert svc.read_stamp(jpeg(gps=False)) == (None, None, None)
    assert svc.read_stamp(b"not a picture") == (None, None, None)


def test_a_picture_is_added_places_the_building_and_is_served_privately(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"), about="Two floors, teak roof")
    assert b["about"] == "Two floors, teak roof" and b["latitude"] is None
    r = upload(c, b, jpeg(), stage="before", caption="Front side")
    assert r.status_code == 201, r.text
    photo = r.json()
    assert photo["caption"] == "Front side" and float(photo["latitude"]) == 13.44
    s = statement(c, b)
    assert float(s["building"]["latitude"]) == 13.44 and [
        p["id"] for p in s["photos"]
    ] == [photo["id"]]
    got = c.get(f"/demolition/photos/{photo['id']}/image")
    assert got.status_code == 200 and got.headers["content-type"].startswith("image/")
    assert c.get(f"/media/private/demolition/{b['id']}/x.jpg").status_code in (403, 404)


def test_big_pictures_are_shrunk_and_the_same_one_is_not_kept_twice(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    big = jpeg(size=(4000, 3000))
    pid = upload(c, b, big).json()["id"]
    with Image.open(
        io.BytesIO(c.get(f"/demolition/photos/{pid}/image").content)
    ) as img:
        assert max(img.size) <= 2000
    assert upload(c, b, big).status_code == 409
    assert c.delete(f"/demolition/photos/{pid}").status_code == 204
    assert statement(c, b)["photos"] == [] and upload(c, b, big).status_code == 201


def test_wrong_files_are_refused(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    assert upload(c, b, b"hello", "text/plain").status_code == 415
    assert upload(c, b, b"hello").status_code == 400
    assert upload(c, b, jpeg(), stage="selfie").status_code == 422


def test_an_older_app_saving_the_building_keeps_its_account(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"), about="Keep me")
    body = {
        k: b[k]
        for k in ("name", "client_kind", "direction", "agreed_amount", "place_id")
    }
    assert (
        c.put(f"/demolition/buildings/{b['id']}", json=body).json()["about"]
        == "Keep me"
    )


def test_only_the_owner_adds_or_sees_pictures(client, db):
    act_as(make_user(db, "owner"))
    b = building(client, make_location(db, "Yard"))
    pid = upload(client, b, jpeg()).json()["id"]
    act_as(make_user(db, "manager"))
    assert upload(client, b, jpeg("blue")).status_code == 403
    assert client.get(f"/demolition/photos/{pid}/image").status_code == 403
