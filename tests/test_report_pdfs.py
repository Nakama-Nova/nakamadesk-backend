"""The lists of the timber depot and of demolition as PDFs, each ending with signature lines."""

import io

import pytest
from PIL import Image

from app.core.config import settings
from tests.test_demo_statement_pdf import filled
from tests.test_demolition import building
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_iam_place_scope import place_manager
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import receive, setup_masters


@pytest.fixture(autouse=True)
def media_here(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path / "media"))


def pdf(c, path, **params):
    r = c.get(path, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    return r.content


def sign(c):
    out = io.BytesIO()
    Image.new("RGB", (400, 120), "navy").save(out, "PNG")
    r = c.put(
        "/demolition/my-signature",
        files={"file": ("s.png", out.getvalue(), "image/png")},
    )
    assert r.status_code == 204, r.text


def test_the_timber_stock_and_a_lot_ledger_print(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    lot = receive(c, sp, gr, yard, permit_no="TP-118").json()
    c.post(
        f"/timber/lots/{lot['id']}/issue", json={"pieces": 5, "note": "doors & frames"}
    )
    stock = pdf(c, "/timber/lots.pdf", status="all", q="TL")
    ledger = pdf(c, f"/timber/lots/{lot['id']}/ledger.pdf")
    pdf(c, "/timber/lots.pdf", place_id=str(yard.id), species_id=sp["id"])
    pdf(c, "/timber/lots.pdf", q="nothing-matches")  # an empty list still prints
    sign(c)  # the printer's own picture goes in the signature
    assert len(pdf(c, "/timber/lots.pdf", status="all", q="TL")) > len(stock)
    assert len(pdf(c, f"/timber/lots/{lot['id']}/ledger.pdf")) > len(ledger)


def test_timber_printouts_keep_to_the_yards_you_may_see(client, db):
    mine, theirs = make_location(db, "Mine"), make_location(db, "Theirs")
    owner = make_user(db, "owner")
    act_as(owner)
    sp, gr = setup_masters(client)
    lot = receive(client, sp, gr, theirs).json()
    receive(client, sp, gr, mine)
    act_as(place_manager(db, client, mine))
    assert client.get(f"/timber/lots/{lot['id']}/ledger.pdf").status_code == 403
    assert client.get("/timber/lots.pdf").status_code == 200
    act_as(make_user(db, "worker"))
    assert client.get("/timber/lots.pdf").status_code == 403
    act_as(owner)
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/timber/lots/{missing}/ledger.pdf").status_code == 404


def test_all_demolition_buildings_and_the_unsold_items_print(client_as, db):
    c, _ = client_as("owner")
    pdf(c, "/demolition/buildings.pdf")  # nothing recorded yet
    pdf(c, "/demolition/for-sale.pdf")
    filled(c, db)
    filled(c, db, name="Second", client_kind="private", client_name="R & D <Co>")
    one = pdf(c, "/demolition/buildings.pdf")
    unsold = pdf(c, "/demolition/for-sale.pdf")
    sign(c)
    assert len(pdf(c, "/demolition/buildings.pdf")) > len(one)
    assert len(pdf(c, "/demolition/for-sale.pdf")) > len(unsold)


def test_demolition_lists_follow_the_rights(client, db):
    act_as(make_user(db, "owner"))
    building(client, make_location(db, "Yard"))
    assert client.get("/demolition/buildings.pdf").status_code == 200
    act_as(make_user(db, "worker"))
    assert client.get("/demolition/buildings.pdf").status_code == 403
    assert client.get("/demolition/for-sale.pdf").status_code == 403
