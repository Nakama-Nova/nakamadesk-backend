"""A manager's post goes live only when the owner approves exactly what they read."""

import re
import uuid

from app.models.audit_log import AuditLog
from tests.test_journal import delete, new_post, save


def act(client, people, role, post, action, **body):
    return client.post(
        f"/site/journal/{post['id']}/{action}",
        headers=people[role]["h"],
        json={"version": post["version"], **body},
    )


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def published(client, people, **over):
    p = new_post(client, people, "owner", **over)
    return ok(act(client, people, "owner", p, "publish"))


def test_a_managers_post_goes_live_only_on_approval(client, people):
    p = new_post(client, people, "manager")
    p = ok(act(client, people, "manager", p, "submit"))
    assert p["draft_state"] == "submitted" and p["live"] is None
    assert act(client, people, "manager", p, "publish").status_code == 403
    p = ok(act(client, people, "owner", p, "publish"))
    assert p["live"]["title"] == "Teak week"
    assert p["draft"] is None and p["draft_state"] is None
    assert p["slug"] and p["published_on"]


def test_editing_a_live_post_leaves_it_showing(client, people):
    p = new_post(client, people, "manager")
    p = ok(act(client, people, "owner", p, "publish"))
    p = ok(save(client, people, "manager", p, title="New words"))
    assert p["live"]["title"] == "Teak week" and p["draft"]["title"] == "New words"


def test_the_owner_cannot_approve_unseen_text(client, people):
    p = new_post(client, people, "manager")
    seen = ok(act(client, people, "manager", p, "submit"))
    after = ok(save(client, people, "manager", seen, title="Slipped in"))
    assert act(client, people, "owner", seen, "publish").status_code == 409
    assert after["draft_state"] == "editing"


def test_send_back_with_a_note(client, people):
    p = new_post(client, people, "manager")
    assert act(client, people, "owner", p, "return", note="x").status_code == 409
    p = ok(act(client, people, "manager", p, "submit"))
    assert act(client, people, "owner", p, "return", note=" ").status_code == 422
    assert act(client, people, "manager", p, "return", note="x").status_code == 403
    p = ok(act(client, people, "owner", p, "return", note="Add a photo"))
    assert p["draft_state"] == "returned" and p["review_note"] == "Add a photo"


def test_a_summary_is_needed(client, people):
    p = new_post(client, people, "manager", summary="")
    assert act(client, people, "manager", p, "submit").status_code == 422
    assert act(client, people, "owner", p, "publish").status_code == 422


def test_nothing_to_send_or_take_down_is_a_409(client, people):
    p = new_post(client, people, "owner")
    assert act(client, people, "owner", p, "unpublish").status_code == 409
    p = ok(act(client, people, "owner", p, "publish"))
    assert act(client, people, "owner", p, "publish").status_code == 409
    assert act(client, people, "owner", p, "submit").status_code == 409


def test_a_manager_cannot_submit_the_owners_post(client, people):
    p = new_post(client, people, "owner")
    assert act(client, people, "manager", p, "submit").status_code == 403


def test_slug_from_title(client, people):
    word = uuid.uuid4().hex[:6]
    first = published(client, people, title=f"Teak Week {word}: 2026!")
    assert first["slug"] == f"teak-week-{word}-2026"
    again = published(client, people, title=f"Teak Week {word}: 2026!")
    assert again["slug"] == f"teak-week-{word}-2026-2"
    reserved = published(client, people, title="Care for carved wood")
    assert re.match(r"^care-for-carved-wood-\d+$", reserved["slug"])
    telugu = published(client, people, title="టేకు వారం")
    assert re.match(r"^post-[0-9a-f]{8}$", telugu["slug"])
    long = published(client, people, title="a" * 120)
    assert len(long["slug"]) <= 80


def test_take_down_and_publish_again_keeps_address_and_date(client, people):
    p = published(client, people, title=f"Keep {uuid.uuid4().hex[:6]}")
    down = ok(act(client, people, "owner", p, "unpublish"))
    assert down["live"] is None and down["draft_state"] == "editing"
    changed = ok(save(client, people, "owner", down, title="Renamed"))
    up = ok(act(client, people, "owner", changed, "publish"))
    assert (up["slug"], up["published_on"]) == (p["slug"], p["published_on"])


def test_take_down_keeps_a_newer_draft(client, people):
    p = published(client, people)
    p = ok(save(client, people, "owner", p, title="Newer"))
    down = ok(act(client, people, "owner", p, "unpublish"))
    assert down["draft"]["title"] == "Newer" and down["live"] is None


def test_a_manager_cannot_take_down_or_delete_a_published_post(client, people):
    p = new_post(client, people, "manager")
    p = ok(act(client, people, "owner", p, "publish"))
    assert act(client, people, "manager", p, "unpublish").status_code == 403
    assert delete(client, people, "manager", p).status_code == 403
    p = ok(act(client, people, "owner", p, "unpublish"))
    assert delete(client, people, "manager", p).status_code == 403


def test_each_step_is_audited(client, people, db):
    p = new_post(client, people, "manager")
    p = ok(act(client, people, "manager", p, "submit"))
    p = ok(act(client, people, "owner", p, "return", note="again"))
    p = ok(act(client, people, "manager", p, "submit"))
    p = ok(act(client, people, "owner", p, "publish"))
    ok(act(client, people, "owner", p, "unpublish"))
    actions = {a.action for a in db.query(AuditLog).filter(AuditLog.row_id == p["id"])}
    assert {"create", "submit", "return", "publish", "unpublish"} <= actions
