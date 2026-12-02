"""The place and time printed on a picture by GPS camera apps."""

import io
from datetime import datetime
from decimal import Decimal

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services import stamp_reader as sr
from tests.test_demo_photos import jpeg, on_disk, upload  # noqa: F401
from tests.test_demolition import building, statement
from tests.test_iam import seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401

HERE = (Decimal("13.440123"), Decimal("79.550456"))
# the layout GPS Map Camera prints (the place here is made up)
CARD = """Sample Town, Andhra Pradesh, India
Ab12+3cd, Temple Street, Sample Town, Andhra Pradesh
517000, India
Lat 13.440123\xb0 Long 79.55046\xb0
Wednesday, 02/12/2026 10:51 PM GMT +05:30
Note : Captured by GPS Map Camera"""


def test_the_gps_map_camera_card_is_understood():
    assert sr.parse_place(CARD) == (Decimal("13.440123"), Decimal("79.550460"))
    assert sr.parse_taken(CARD) == datetime(2026, 12, 2, 22, 51)
    assert (
        sr.parse_address(CARD)
        == "Temple Street, Sample Town, Andhra Pradesh, 517000, India"
    )
    assert sr.parse_address("Lat 13.4401 Long 79.5504") is None
    assert sr.parse_address("A sign\nsaying hello\nLat 13.4401 Long 79.5504") is None


@pytest.mark.parametrize(
    "words",
    [
        "Puttur, Andhra Pradesh\nLat 13.440123\xb0 Long 79.550456\xb0",
        "Latitude: 13.440123\nLongitude: 79.550456",
        "lat = 13,440123  lng = 79,550456",
        "13.440123, 79.550456",
        "13.440123\xb0N 79.550456\xb0E",
    ],
)
def test_coordinates_are_found_however_the_app_writes_them(words):
    assert sr.parse_place(words) == HERE


def test_degrees_minutes_seconds():
    lat, lon = sr.parse_place("13\xb026'24.44\"N 79\xb033'01.64\"E")
    assert abs(lat - HERE[0]) < Decimal("0.001") and abs(lon - HERE[1]) < Decimal(
        "0.001"
    )


@pytest.mark.parametrize(
    "words",
    [
        "",
        "Old tahsil office",
        "Rs. 4,00,000",
        "Lat 95.1234 Long 79.5504",
        "Pin 517583",
        "0.0000, 0.0000",
    ],
)
def test_other_words_give_no_place(words):
    assert sr.parse_place(words) == (None, None)


def test_the_stamped_day_is_read_the_indian_way():
    assert sr.parse_taken("Wed, 02/12/2026 03:15 PM GMT +05:30") == datetime(
        2026, 12, 2, 15, 15
    )
    assert sr.parse_taken("30-11-26") == datetime(2026, 11, 30)
    assert sr.parse_taken("31/13/2026") is None and sr.parse_taken("no date") is None


def stamped() -> bytes:
    """A picture laid out like a GPS Map Camera one: bright floor, a little map, a dark box."""
    img = Image.new("RGB", (1200, 1600), (60, 40, 30))
    draw = ImageDraw.Draw(img)
    draw.polygon(
        ((0, 940), (900, 1600), (0, 1600)), fill=(215, 190, 140)
    )  # a lit floor
    draw.rectangle((44, 1268, 347, 1577), fill=(110, 130, 100))  # the map
    draw.rectangle((370, 1268, 1156, 1577), fill=(38, 34, 30))
    big, small = ImageFont.load_default(size=40), ImageFont.load_default(size=30)
    draw.text((392, 1305), "Sample Town, Andhra Pradesh, India", fill="white", font=big)
    for y, words in (
        (1362, "Ab12+3cd, Temple Street, Sample Town, Andhra Pradesh"),
        (1400, "517000, India"),
        (1438, "Lat 13.440123\xb0 Long 79.550456\xb0"),
        (1476, "Wednesday, 02/12/2026 03:15 PM GMT +05:30"),
        (1514, "Note : Captured by GPS Map Camera"),
    ):
        draw.text((392, y), words, fill="white", font=small)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue()


@pytest.mark.skipif(not sr.available(), reason="tesseract is not installed here")
def test_a_stamp_is_read_off_a_picture():
    lat, lon, taken, address = sr.read_printed(stamped())
    assert (lat, lon) == HERE and taken == datetime(2026, 12, 2, 15, 15)
    assert "517000" in address


def test_an_upload_uses_the_stamp_when_the_file_has_no_place(
    client_as, db, monkeypatch
):
    monkeypatch.setattr(
        sr,
        "read_printed",
        lambda data: (*HERE, datetime(2026, 12, 2, 15, 15), "Temple Street, 517000"),
    )
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    p = upload(c, b, jpeg(gps=False)).json()
    assert (
        p["place_from"] == "stamp"
        and float(p["latitude"]) == 13.440123
        and p["taken_at"].startswith("2026-12-02T15:15")
    )
    assert (
        upload(c, b, jpeg("blue")).json()["place_from"] == "file"
    )  # the file's own tags win


def test_a_place_can_be_typed_from_the_stamp_and_corrects_the_building(
    client_as, db, monkeypatch
):
    monkeypatch.setattr(sr, "read_printed", lambda data: (None, None, None, None))
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    p = upload(c, b, jpeg(gps=False)).json()
    assert p["place_from"] is None and p["latitude"] is None
    url = f"/demolition/photos/{p['id']}/place"
    assert c.put(url, json={"text": "near the temple"}).status_code == 422
    r = c.put(url, json={"text": "Lat 13.44 Long 79.55"})
    assert r.status_code == 422  # too few figures to be a place
    assert (
        c.put(url, json={"text": "Lat 13.4401 Long 79.5504"}).json()["place_from"]
        == "typed"
    )
    c.put(url, json={"text": "13.440123, 79.550456"})
    assert float(statement(c, b)["building"]["latitude"]) == 13.440123
