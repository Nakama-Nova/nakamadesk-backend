"""Place boundaries drawn on the map: the geometry, saving one, and matching a GPS fix."""

import uuid

import pytest

from app.models.plant_unit import PlantUnit
from app.services import geo_polygon as geo
from app.services import plant_unit_service

# A 100 m x 60 m rectangle near Bengaluru, [lon, lat] corners, closed.
LAT, LON = 12.9000, 77.5000
DLAT = 60 / 111_000
DLON = 100 / (111_000 * 0.9748)


def rect(lat=LAT, lon=LON, w=DLON, h=DLAT):
    return [[lon, lat], [lon + w, lat], [lon + w, lat + h], [lon, lat + h], [lon, lat]]


def poly(ring):
    return {"type": "Polygon", "coordinates": [ring]}


# ---- geometry, no database ----


def test_a_closed_rectangle_is_valid_and_measured():
    geo.validate(rect())
    assert geo.area_m2(rect()) == pytest.approx(6000, rel=0.02)
    assert geo.radius_m(rect()) == pytest.approx(58, rel=0.05)


BOWTIE = [
    [LON, LAT],
    [LON + DLON, LAT + DLAT],
    [LON + DLON, LAT],
    [LON, LAT + DLAT],
    [LON, LAT],
]
SPIKE = [
    [LON, LAT],
    [LON + DLON, LAT],
    [LON - DLON, LAT],
    [LON, LAT + DLAT],
    [LON, LAT],
]


@pytest.mark.parametrize(
    "bad,words",
    [
        (rect()[:-1], "not closed"),
        ([[LON, LAT], [LON, LAT], [LON, LAT + 1e-4], [LON, LAT]], "twice"),
        ([[LON, LAT], [LON + DLON, LAT], [LON, LAT]], "not closed"),
        (BOWTIE, "crosses"),
        (
            [[LON, LAT], [LON + 1e-6, LAT], [LON + 1e-6, LAT + 1e-6], [LON, LAT]],
            "too small",
        ),
        ([[LON, LAT], [LON + 1, LAT], [LON + 1, LAT + 1], [LON, LAT]], "further than"),
        ([[LON, 95], [LON + DLON, 95], [LON, 94], [LON, 95]], "outside the world"),
        (SPIKE, "folds back|crosses"),
    ],
)
def test_bad_loops_are_refused_in_plain_words(bad, words):
    with pytest.raises(ValueError, match=words):
        geo.validate(bad)


def test_point_in_polygon_including_a_concave_shape():
    r = rect()
    assert geo.contains(r, LAT + DLAT / 2, LON + DLON / 2)
    assert geo.contains(r, LAT, LON + DLON / 2)  # on the edge
    assert not geo.contains(r, LAT + 2 * DLAT, LON + DLON / 2)
    # an L shape: the missing corner is outside
    el = [
        [LON, LAT],
        [LON + DLON, LAT],
        [LON + DLON, LAT + DLAT / 2],
        [LON + DLON / 2, LAT + DLAT / 2],
        [LON + DLON / 2, LAT + DLAT],
        [LON, LAT + DLAT],
        [LON, LAT],
    ]
    geo.validate(el)
    assert geo.contains(el, LAT + DLAT * 0.25, LON + DLON * 0.9)
    assert not geo.contains(el, LAT + DLAT * 0.9, LON + DLON * 0.9)


def test_overlap():
    a = rect()
    assert geo.overlap(a, rect(lon=LON + DLON / 2))  # crossing edges
    inner = rect(lat=LAT + DLAT / 4, lon=LON + DLON / 4, w=DLON / 2, h=DLAT / 2)
    assert geo.overlap(a, inner) and geo.overlap(inner, a)  # one inside the other
    assert not geo.overlap(a, rect(lon=LON + 2 * DLON))


# ---- saving and matching ----


@pytest.fixture(autouse=True)
def only_my_units(db):
    db.query(PlantUnit).update({PlantUnit.is_active: False})
    db.commit()


def body(name, ring=None, **kw):
    out = {
        "name": f"{name} {uuid.uuid4().hex[:6]}",
        "code": uuid.uuid4().hex[:8],
        "latitude": 1,
        "longitude": 1,
        "radius_m": 5,
        **kw,
    }
    if ring is not None:
        out["boundary"] = poly(ring)
    return out


def at(c, lat, lon):
    return c.get(
        "/plant-units/locate", params={"latitude": lat, "longitude": lon}
    ).json()


def test_saving_an_outline_sets_the_centre_and_it_matches_fixes(client_as, db):
    c, _ = client_as("owner")
    r = c.post("/plant-units/", json=body("Yard", rect()))
    assert r.status_code == 201, r.text
    unit = r.json()
    assert unit["boundary"]["coordinates"][0][0] == rect()[0]
    assert unit["latitude"] == pytest.approx(LAT + DLAT / 2, abs=1e-4)
    assert unit["radius_m"] == pytest.approx(58, rel=0.05)
    assert at(c, LAT + DLAT / 2, LON + DLON / 2)["plant_unit_id"] == unit["id"]
    # outside the rectangle, though inside the circle that would hold it
    assert at(c, LAT - DLAT / 4, LON + DLON / 2)["plant_unit_id"] is None
    # the fix path uses the same answer
    db.expire_all()
    where = plant_unit_service.locate(db, LAT + DLAT / 2, LON + DLON / 2, 5)
    assert str(where.plant_unit_id) == unit["id"]
    assert (
        plant_unit_service.locate(db, LAT - DLAT / 4, LON + DLON / 2, 5).plant_unit_id
        is None
    )


def test_a_bad_loop_is_422_and_overlap_is_409(client_as):
    c, _ = client_as("owner")
    assert c.post("/plant-units/", json=body("Open", rect()[:-1])).status_code == 422
    assert c.post("/plant-units/", json=body("Self", BOWTIE)).status_code == 422
    assert c.post("/plant-units/", json=body("A", rect())).status_code == 201
    over = c.post("/plant-units/", json=body("B", rect(lon=LON + DLON / 2)))
    assert over.status_code == 409 and "overlaps" in over.json()["detail"]
    assert (
        c.post("/plant-units/", json=body("C", rect(lon=LON + 2 * DLON))).status_code
        == 201
    )


def test_an_update_keeps_or_removes_the_outline(client_as):
    c, _ = client_as("owner")
    unit = c.post("/plant-units/", json=body("Yard", rect())).json()
    circle_only = {
        "name": unit["name"],
        "code": unit["code"],
        "latitude": 1,
        "longitude": 1,
        "radius_m": 5,
    }
    # an old client that only knows circles: the outline and its centre stay
    old = c.put(f"/plant-units/{unit['id']}", json=circle_only)
    assert old.status_code == 200
    assert old.json()["boundary"] is not None
    assert old.json()["latitude"] == pytest.approx(LAT + DLAT / 2, abs=1e-4)
    # editing its own outline is not an overlap with itself
    bigger = {**circle_only, "boundary": poly(rect(w=DLON * 1.1))}
    assert c.put(f"/plant-units/{unit['id']}", json=bigger).status_code == 200
    # null goes back to the circle
    gone = c.put(
        f"/plant-units/{unit['id']}",
        json={
            **circle_only,
            "latitude": LAT,
            "longitude": LON,
            "radius_m": 30,
            "boundary": None,
        },
    )
    assert gone.json()["boundary"] is None and gone.json()["radius_m"] == 30


def test_circles_still_work_and_an_outline_beats_a_circle(client_as):
    c, _ = client_as("owner")
    circle = c.post(
        "/plant-units/",
        json=body(
            "Circle", latitude=LAT + DLAT / 2, longitude=LON + DLON / 2, radius_m=300
        ),
    ).json()
    outlined = c.post("/plant-units/", json=body("Outlined", rect())).json()
    assert at(c, LAT + DLAT / 2, LON + DLON / 2)["plant_unit_id"] == outlined["id"]
    assert at(c, LAT - DLAT, LON)["plant_unit_id"] == circle["id"]


def test_only_an_owner_can_draw(client_as):
    c, _ = client_as("manager")
    assert c.post("/plant-units/", json=body("Nope", rect())).status_code == 403
