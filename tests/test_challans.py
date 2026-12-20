"""Delivery challans: numbered, printed, cancelled, never deleted."""


def _body(**over):
    line = {"description": "Teak door frame", "quantity": "2", "value": "9000"}
    return {"reason": "job_work", "party_name": "Ravi Carvers", "lines": [line]} | over


def test_issue_print_find_and_cancel(auth_client):
    first = auth_client.post("/challans", json=_body(vehicle_no="KA 12 A 1234"))
    assert first.status_code == 201, first.text
    second = auth_client.post("/challans", json=_body(party_name="Coorg Polish"))
    number = first.json()["number"]
    assert number.startswith("DC-")
    assert int(second.json()["number"][-4:]) == int(number[-4:]) + 1

    found = auth_client.get("/challans", params={"search": "ravi"}).json()
    assert number in [c["number"] for c in found]
    assert all(c["party_name"] == "Ravi Carvers" for c in found)

    url = f"/challans/{first.json()['id']}"
    pdf = auth_client.get(f"{url}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    done = auth_client.post(f"{url}/cancel", json={"reason": "wrong lorry"})
    assert done.status_code == 200 and done.json()["cancelled_at"]
    assert (
        auth_client.post(f"{url}/cancel", json={"reason": "x y z"}).status_code == 409
    )
    assert auth_client.get(f"{url}/pdf").content.startswith(b"%PDF")


def test_a_challan_needs_goods_and_a_name(auth_client):
    assert auth_client.post("/challans", json=_body(lines=[])).status_code == 422
    assert auth_client.post("/challans", json=_body(party_name="  ")).status_code == 422
    missing = _body(sale_id="00000000-0000-0000-0000-000000000000")
    assert auth_client.post("/challans", json=missing).status_code == 404


def test_signed_out_sees_nothing(client):
    assert client.get("/challans").status_code == 401


def test_goods_coming_back_are_tracked_and_never_pass_what_went_out(auth_client):
    c = auth_client.post("/challans", json=_body()).json()
    url = f"/challans/{c['id']}"
    first = auth_client.post(
        f"{url}/returns", json={"line": 0, "quantity": "1", "note": "polished"}
    )
    assert first.status_code == 200, first.text
    line = first.json()["lines"][0]
    assert line["returned"] == "1" and line["returns"][0]["note"] == "polished"
    assert (
        auth_client.post(
            f"{url}/returns", json={"line": 0, "quantity": "1.5"}
        ).status_code
        == 422
    )
    assert (
        auth_client.post(
            f"{url}/returns", json={"line": 3, "quantity": "1"}
        ).status_code
        == 404
    )
    assert (
        auth_client.post(
            f"{url}/returns", json={"line": 0, "quantity": "0"}
        ).status_code
        == 422
    )
    done = auth_client.post(f"{url}/returns", json={"line": 0, "quantity": "1"})
    assert done.json()["lines"][0]["returned"] == "2"
    assert auth_client.get(f"{url}/pdf").content.startswith(b"%PDF")
    auth_client.post(f"{url}/cancel", json={"reason": "wrong lorry"})
    assert (
        auth_client.post(
            f"{url}/returns", json={"line": 0, "quantity": "1"}
        ).status_code
        == 409
    )
