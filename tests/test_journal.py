"""Journal posts: who may write, drafts, versions and deleting."""

import pytest

POST = {
    "title": "Teak week",
    "summary": "New teak in.",
    "body": "Hello",
    "tags": [],
    "cover_photo_id": None,
}


def new_post(client, people, role="manager", **over):
    r = client.post("/site/journal", headers=people[role]["h"], json={**POST, **over})
    assert r.status_code == 201, r.text
    return r.json()


def save(client, people, role, post, version=None, **over):
    return client.put(
        f"/site/journal/{post['id']}",
        headers=people[role]["h"],
        json={**POST, **over, "version": version or post["version"]},
    )


def delete(client, people, role, post):
    return client.delete(
        f"/site/journal/{post['id']}",
        headers=people[role]["h"],
        params={"version": post["version"]},
    )


def test_owner_and_manager_can_write_others_cannot(client, people):
    for role in ("owner", "manager"):
        new_post(client, people, role)
    for role in ("sales", "achari", "worker", "artisan"):
        h = people[role]["h"]
        assert client.post("/site/journal", headers=h, json=POST).status_code == 403
        assert client.get("/site/journal", headers=h).status_code == 403


def test_a_new_post_is_an_unpublished_draft(client, people):
    p = new_post(client, people)
    assert p["live"] is None and p["slug"] is None and p["published_on"] is None
    assert p["draft_state"] == "editing" and p["version"] == 1
    assert p["draft"]["title"] == "Teak week"
    rows = client.get("/site/journal", headers=people["manager"]["h"]).json()
    row = next(r for r in rows if r["id"] == p["id"])
    assert row["status"] == "editing" and row["mine"] is True


def test_a_manager_sees_all_but_edits_only_their_own(client, people):
    theirs = new_post(client, people, "owner")
    r = client.get(f"/site/journal/{theirs['id']}", headers=people["manager"]["h"])
    assert r.status_code == 200 and r.json()["can_edit"] is False
    assert r.json()["can_publish"] is False
    assert save(client, people, "manager", theirs).status_code == 403
    mine = new_post(client, people, "manager")
    assert save(client, people, "owner", mine, title="Edited").status_code == 200


def test_a_stale_save_is_a_409(client, people):
    p = new_post(client, people)
    assert save(client, people, "manager", p, title="First").status_code == 200
    r = save(client, people, "manager", p, title="Second")
    assert r.status_code == 409 and "changed since" in r.json()["detail"]
    now = client.get(f"/site/journal/{p['id']}", headers=people["manager"]["h"])
    assert now.json()["draft"]["title"] == "First" and now.json()["version"] == 2


@pytest.mark.parametrize(
    "over",
    [
        {"title": ""},
        {"title": "   "},
        {"title": "x" * 121},
        {"summary": "x" * 201},
        {"body": "x" * 20001},
        {"tags": ["a"] * 6},
        {"tags": ["x" * 31]},
    ],
)
def test_content_limits(client, people, over):
    r = client.post(
        "/site/journal", headers=people["owner"]["h"], json={**POST, **over}
    )
    assert r.status_code == 422, r.text


def test_delete_rules(client, people):
    mine = new_post(client, people, "manager")
    theirs = new_post(client, people, "owner")
    assert delete(client, people, "manager", theirs).status_code == 403
    assert delete(client, people, "manager", mine).status_code == 204
    assert delete(client, people, "owner", theirs).status_code == 204
    r = client.get(f"/site/journal/{mine['id']}", headers=people["owner"]["h"])
    assert r.status_code == 404


def test_the_admin_page_has_the_journal(client):
    page = client.get("/site/admin").text
    assert 'id="journal"' in page
    script = page.split("// journal start")[1].split("// journal end")[0]
    assert "innerHTML" not in script and "/site/journal" in script


def test_typed_text_never_becomes_an_address_in_the_preview(client):
    page = client.get("/site/admin").text
    script = page.split("// journal start")[1].split("// journal end")[0]
    assert ".href" not in script and ".src = target" not in script
