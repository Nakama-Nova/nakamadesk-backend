"""A production job shows the designs of the product it makes, and where each is carved."""

# ruff: noqa: F811 -- the imported names are pytest fixtures

from tests.test_lab_carvings import (  # noqa: F401
    cabinet,
    carving,
    definition,
    design_with_picture,
    new_design,
    put_carvings,
    where,
)


def job_for(client, people, **what):
    r = client.post("/production/jobs", headers=people["owner"]["h"], json=what)
    assert r.status_code == 201, r.text
    return r.json()


def designs_of(client, people, job, role="achari"):
    return client.get(
        f"/production/jobs/{job['id']}/designs", headers=people[role]["h"]
    )


def picture(client, people, job, design, role="achari"):
    return client.get(
        f"/production/jobs/{job['id']}/designs/{design['id']}/image",
        headers=people[role]["h"],
    )


def test_carved_and_linked_designs_with_their_pictures(client, people, cabinet, where):
    lotus = design_with_picture(client, people)
    border = new_design(client, people, "Vine border")
    left, right = definition(client, people, cabinet)["parts"]
    rows = [
        carving(left, lotus, margin_mm=30, note="upright"),
        carving(right, lotus, margin_mm=30, mirror=True),
    ]
    assert put_carvings(client, people, cabinet, rows).status_code == 200
    r = client.post(
        f"/designs/{border['id']}/products",
        headers=people["owner"]["h"],
        json={"item_id": cabinet["id"]},
    )
    assert r.status_code in (200, 201), r.text
    job = job_for(client, people, item_id=cabinet["id"])

    got = designs_of(client, people, job)
    assert got.status_code == 200, got.text
    first, second = got.json()  # by name
    assert (first["name"], first["has_image"]) == ("Lotus panel", True)
    assert first["carved"] == [
        "Left door, front face, 30 mm from the edge: upright",
        "Right door, front face, 30 mm from the edge, mirrored",
    ]
    assert (second["name"], second["has_image"], second["carved"]) == (
        "Vine border",
        False,
        [],
    )
    assert picture(client, people, job, lotus).content == lotus["data"]
    assert picture(client, people, job, border).status_code == 404


def test_only_this_jobs_designs_are_served(client, people, cabinet, where):
    elsewhere = design_with_picture(client, people, "Temple pillar")
    job = job_for(client, people, item_id=cabinet["id"])
    assert designs_of(client, people, job).json() == []
    assert picture(client, people, job, elsewhere).status_code == 404

    one_off = job_for(client, people, custom_desc="Pooja mandir")
    assert designs_of(client, people, one_off).json() == []
    assert picture(client, people, one_off, elsewhere).status_code == 404

    assert designs_of(client, people, job, role="sales").status_code == 403
    assert picture(client, people, job, elsewhere, role="sales").status_code == 403
