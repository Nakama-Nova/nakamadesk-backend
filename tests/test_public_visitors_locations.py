from datetime import timedelta

from app.models.plant_unit import PlantUnit
from app.models.site_content import SiteHit
from app.services.site_service import today_india


def test_public_visitors(client, db_session):
    today = today_india()
    yesterday = today - timedelta(days=1)
    db_session.add_all(
        [
            SiteHit(day=yesterday, kind="view", key="/", count=5),
            SiteHit(day=today, kind="view", key="/shop", count=3),
            SiteHit(day=today, kind="event", key="add_to_cart", count=10),
        ]
    )
    db_session.commit()

    r = client.get("/public/visitors")
    assert r.status_code == 200
    assert r.json() == {"total_visitors": 8, "today_visitors": 3}


def test_public_locations(client, db_session):
    db_session.add_all(
        [
            PlantUnit(
                name="Tirupati Showroom",
                code="SHP1",
                kind="shop",
                state="Andhra Pradesh",
                latitude=13.6288,
                longitude=79.4192,
                radius_m=100,
                is_active=True,
            ),
            PlantUnit(
                name="Old Shed",
                code="OLD1",
                kind="plant",
                latitude=13.6,
                longitude=79.4,
                radius_m=100,
                is_active=False,
            ),
        ]
    )
    db_session.commit()

    r = client.get("/public/locations")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0] == {
        "name": "Tirupati Showroom",
        "kind": "shop",
        "state": "Andhra Pradesh",
        "latitude": 13.6288,
        "longitude": 79.4192,
    }
