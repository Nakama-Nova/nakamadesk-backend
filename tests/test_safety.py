"""The accident register: record, follow up, close, print; nothing is deleted."""

from datetime import timedelta

from app.services.profit_service import india_today
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def _body(**over):
    return {
        "kind": "injury",
        "severity": "first_aid",
        "person_name": "Ramu <A> & Co",
        "person_role": "casual labour",
        "what_happened": "A plank slipped while unloading",
        "injury": "Cut on left hand",
        "treatment": "Cleaned and bandaged on site",
        **over,
    }


def test_record_follow_up_close_and_print(auth_client):
    made = auth_client.post("/safety/incidents", json=_body(days_lost=2))
    assert made.status_code == 201, made.text
    row = made.json()
    assert row["number"].startswith("ACC-") and row["status"] == "open"

    url = f"/safety/incidents/{row['id']}"
    done = auth_client.patch(
        url, json={"corrective_action": "Stack planks flat", "status": "closed"}
    )
    assert done.status_code == 200 and done.json()["closed_on"]
    assert done.json()["what_happened"] == row["what_happened"]
    again = auth_client.patch(url, json={"status": "open"}).json()
    assert again["closed_on"] is None

    listed = auth_client.get("/safety/incidents").json()
    assert row["number"] in [x["number"] for x in listed]
    assert (
        auth_client.get("/safety/incidents", params={"status": "closed"}).json() == []
    )

    pdf = auth_client.get("/safety/register.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    old = {"from": "2020-01-01", "to": "2020-01-31"}
    assert auth_client.get("/safety/register.pdf", params=old).content.startswith(
        b"%PDF"
    )
    assert auth_client.delete(url).status_code in (404, 405)


def test_a_record_needs_a_story_a_real_day_and_real_links(auth_client):
    assert auth_client.post("/safety/incidents", json=_body(what_happened="  ")).status_code == 422  # fmt: skip
    tomorrow = str(india_today() + timedelta(days=1))
    assert auth_client.post("/safety/incidents", json=_body(occurred_on=tomorrow)).status_code == 422  # fmt: skip
    nobody = "00000000-0000-0000-0000-000000000000"
    assert auth_client.post("/safety/incidents", json=_body(place_id=nobody)).status_code == 404  # fmt: skip
    assert auth_client.post("/safety/incidents", json=_body(kind="fire")).status_code == 422  # fmt: skip


def test_signed_out_sees_nothing(client):
    assert client.get("/safety/incidents").status_code == 401
