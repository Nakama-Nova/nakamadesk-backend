"""Journal photos, and what the text may link to."""

import pytest

from app.models.journal import JournalPhoto
from tests.test_journal import delete, new_post, save
from tests.test_public_api import png_bytes


def upload(client, people, role, post, data=None, name="a.png", ctype="image/png"):
    return client.post(
        f"/site/journal/{post['id']}/photos",
        headers=people[role]["h"],
        files={"file": (name, data if data is not None else png_bytes(), ctype)},
        data={"alt": "A panel"},
    )


def test_a_photo_is_stored_and_usable_in_the_text(client, people, store):
    p = new_post(client, people)
    r = upload(client, people, "manager", p)
    assert r.status_code == 201, r.text
    photo = r.json()
    assert photo["url"].startswith("/media/public/") and photo["alt"] == "A panel"
    r = save(
        client, people, "manager", p,
        cover_photo_id=photo["id"], body=f"![a]({photo['url']})",
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["photos"] == [photo]


def test_only_pictures(client, people, store):
    p = new_post(client, people)
    glb = b"glTF\x02\x00\x00\x00\x1c\x00\x00\x00" + b"\x00" * 16
    r = upload(client, people, "manager", p, glb, "m.glb", "model/gltf-binary")
    assert r.status_code == 415
    assert upload(client, people, "manager", p, b"nope").status_code == 400
    assert not store.objects


def test_the_twenty_first_photo_is_refused(client, people, store, db):
    p = new_post(client, people)
    db.add_all(
        JournalPhoto(post_id=p["id"], storage_key=f"public/x/{i}.png", storage="public")
        for i in range(20)
    )
    db.commit()
    r = upload(client, people, "manager", p)
    assert r.status_code == 409 and "20" in r.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        "[x](javascript:alert(1))",
        "[x](//evil.example)",
        "[x](/\evil.example)",
        "[x](http://a.example)",
        "![x](https://evil.example/a.png)",
        "![x](/media/public/other.png)",
    ],
)
def test_unsafe_targets_are_refused(client, people, body):
    p = new_post(client, people)
    r = save(client, people, "manager", p, body=body)
    assert r.status_code == 422, r.text


def test_another_posts_photo_is_refused(client, people, store):
    a, b = new_post(client, people), new_post(client, people)
    photo = upload(client, people, "manager", a).json()
    assert (
        save(client, people, "manager", b, cover_photo_id=photo["id"]).status_code
        == 422
    )
    r = save(client, people, "manager", b, body=f"![a]({photo['url']})")
    assert r.status_code == 422


def test_a_new_post_cannot_carry_unsafe_links(client, people):
    r = client.post(
        "/site/journal",
        headers=people["owner"]["h"],
        json={"title": "t", "body": "[x](javascript:1)"},
    )
    assert r.status_code == 422


def test_good_links_are_kept(client, people):
    p = new_post(client, people)
    body = "[shop](/shop) and [s](https://example.com/a)"
    assert save(client, people, "manager", p, body=body).status_code == 200


def test_deleting_a_post_removes_its_files(client, people, store):
    p = new_post(client, people)
    key = upload(client, people, "manager", p).json()["url"].removeprefix("/media/")
    assert key in store.objects
    assert delete(client, people, "manager", p).status_code == 204
    assert key not in store.objects


def test_a_manager_cannot_add_photos_to_the_owners_post(client, people, store):
    p = new_post(client, people, "owner")
    assert upload(client, people, "manager", p).status_code == 403
    assert not store.objects


@pytest.mark.parametrize(
    "body",
    ["![a [b]](https://evil.example/a.png)", "![a][r]\n\n[r]: https://evil.example/a.png"],
)  # fmt: skip
def test_disguised_outside_pictures_are_refused(client, people, body):
    p = new_post(client, people)
    assert save(client, people, "manager", p, body=body).status_code == 422


EVIL = "https://evil.example/x.png"


@pytest.mark.parametrize(
    "body",
    [
        f"![a\]]({EVIL})",
        f"![`]`]({EVIL})",
        f"> [p]: {EVIL}\n\n![p]",
        "- [x]: javascript:alert(1)\n\n[click][x]",
        "[a\]b]: javascript:alert(1)\n\n[a\]b]",
        "<http://evil.example>",
        "<javascript:alert(1)>",
        "<someone@evil.example>",
        "[x](/&#47;evil.example)",
        "[x](/&sol;evil.example)",
    ],
)
def test_markdown_tricks_are_refused(client, people, body):
    p = new_post(client, people)
    assert save(client, people, "manager", p, body=body).status_code == 422


def test_ordinary_writing_is_still_accepted(client, people, store):
    p = new_post(client, people)
    url = upload(client, people, "manager", p).json()["url"]
    body = (
        f"Wow! [Price list]: see below. a < b, 5<6.\n\n![A panel]({url})\n\n"
        "[s](https://example.com/?a=1&b=2) <https://example.com/x>"
    ).replace("]:", "] -")
    r = save(client, people, "manager", p, body=body)
    assert r.status_code == 200, r.text
