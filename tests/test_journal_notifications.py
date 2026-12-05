"""The owner hears of a submission; the author hears the decision."""

from tests.test_journal import new_post
from tests.test_journal_approval import act, ok
from tests.test_notifications import ids, started


def about(client, people, role, post, since):
    found = ids(client, people[role]["h"], since).values()
    return [n for n in found if n["target_id"] == post["id"]]


def test_the_owner_hears_of_a_submission(client, people):
    since = started()
    p = new_post(client, people, "manager")
    assert about(client, people, "owner", p, since) == []
    ok(act(client, people, "manager", p, "submit"))
    (n,) = about(client, people, "owner", p, since)
    assert n["kind"] == "journal_submitted" and n["screen"] == "journal"
    for role in ("manager", "sales"):
        assert about(client, people, role, p, since) == []


def test_the_author_hears_the_decision(client, people):
    since = started()
    p = new_post(client, people, "manager")
    p = ok(act(client, people, "manager", p, "submit"))
    p = ok(act(client, people, "owner", p, "return", note="Add a photo"))
    (back,) = about(client, people, "manager", p, since)
    assert back["kind"] == "journal_decided" and "Add a photo" in back["body"]
    assert about(client, people, "owner", p, since) == []  # no longer waiting
    p = ok(act(client, people, "manager", p, "submit"))
    ok(act(client, people, "owner", p, "publish"))
    (live,) = about(client, people, "manager", p, since)
    assert live["id"] != back["id"] and "website" in live["body"]


def test_publishing_ones_own_post_tells_nobody(client, people):
    since = started()
    p = new_post(client, people, "owner")
    ok(act(client, people, "owner", p, "publish"))
    assert about(client, people, "owner", p, since) == []
