"""What the website may read: published words only."""

import uuid

from tests.test_journal import new_post, save
from tests.test_journal_approval import act, ok, published
from tests.test_journal_photos import upload

CARD = {"slug", "title", "summary", "date", "tags", "cover_url", "cover_alt", "minutes"}


def listed(client):
    r = client.get("/public/journal")
    assert r.status_code == 200, r.text
    return {c["slug"]: c for c in r.json()}


def one(client, slug):
    return client.get(f"/public/journal/{slug}")


def test_only_live_posts_are_listed(client, people):
    word = uuid.uuid4().hex
    draft = new_post(client, people, "manager", title=word)
    sent = ok(
        act(client, people, "manager", new_post(client, people, title=word), "submit")
    )
    assert draft["slug"] is None and sent["slug"] is None
    assert word not in client.get("/public/journal").text
    up = published(client, people, title=f"Up {word}")
    assert up["slug"] in listed(client) and one(client, up["slug"]).status_code == 200
    ok(act(client, people, "owner", up, "unpublish"))
    assert up["slug"] not in listed(client)
    assert one(client, up["slug"]).status_code == 404
    assert one(client, "no-such-post").status_code == 404


def test_pending_changes_never_show(client, people):
    up = published(client, people)
    secret = uuid.uuid4().hex
    ok(save(client, people, "owner", up, title=secret, summary=secret, body=secret))
    assert secret not in client.get("/public/journal").text
    assert secret not in one(client, up["slug"]).text


def test_the_card_has_no_staff_fields(client, people):
    up = published(client, people, body="Words", tags=["Care"])
    assert set(listed(client)[up["slug"]]) == CARD
    full = one(client, up["slug"]).json()
    assert set(full) == CARD | {"body"} and full["body"] == "Words"
    assert full["tags"] == ["Care"] and full["date"] == up["published_on"]


def test_cover_and_reading_time(client, people, store):
    p = new_post(client, people, "owner", body="word " * 600)
    photo = upload(client, people, "owner", p).json()
    p = ok(
        save(client, people, "owner", p, body="word " * 600, cover_photo_id=photo["id"])
    )
    up = ok(act(client, people, "owner", p, "publish"))
    card = listed(client)[up["slug"]]
    assert (card["cover_url"], card["cover_alt"]) == (photo["url"], "A panel")
    assert card["minutes"] == 3
    bare = published(client, people, body="")
    card = listed(client)[bare["slug"]]
    assert card["cover_url"] is None and card["cover_alt"] is None
    assert card["minutes"] == 1


def test_paging(client):
    assert client.get("/public/journal", params={"limit": 51}).status_code == 422
    assert client.get("/public/journal", params={"limit": 1}).status_code == 200
