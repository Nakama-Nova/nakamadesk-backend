"""The demolition statement as a PDF, ending with signature lines."""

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


def filled(c, db, **over):
    b = building(c, make_location(db, "Yard"), **over)
    day = str(today())
    post(c, b, "dues", due_date=day, amount="150000")
    post(c, b, "payments", paid_on=day, amount="150000")
    post(c, b, "costs", spent_on=day, kind="load", amount="2000", trips=2)
    post(c, b, "recovered", kind="beam", wood="burma_teak", quantity="118", unit="cft")
    return b


def pdf_of(c, b):
    r = c.get(f"/demolition/buildings/{b['id']}/statement.pdf")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    return r.content


def test_the_statement_prints_with_or_without_a_signature_picture(client_as, db):
    c, _ = client_as("owner")
    b = filled(c, db)
    plain = pdf_of(c, b)
    out = io.BytesIO()
    Image.new("RGB", (400, 120), "navy").save(out, "PNG")
    up = c.put(
        "/demolition/my-signature",
        files={"file": ("s.png", out.getvalue(), "image/png")},
    )
    assert up.status_code == 204, up.text
    assert len(pdf_of(c, b)) > len(plain)  # the picture is in it


def test_a_private_building_with_nothing_recorded_still_prints(client_as, db):
    c, _ = client_as("owner")
    b = building(
        c, make_location(db, "Yard"), client_kind="private", client_name="A Person"
    )
    pdf_of(c, b)


def test_only_those_who_may_read_demolition_can_print(client, db):
    owner = make_user(db, "owner")
    act_as(owner)
    b = filled(client, db)
    act_as(make_user(db, "worker"))
    r = client.get(f"/demolition/buildings/{b['id']}/statement.pdf")
    assert r.status_code == 403
    act_as(owner)
    missing = "00000000-0000-0000-0000-000000000000"
    assert (
        client.get(f"/demolition/buildings/{missing}/statement.pdf").status_code == 404
    )
