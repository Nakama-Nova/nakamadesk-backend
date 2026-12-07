"""
The task board: people see their own work and the work of everyone under them, managers
give tasks down the chart, and workshop jobs show up on the same board.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import create_access_token
from app.models.job_assignment import JobWorkerAssignment
from app.models.production_job import ProductionJob
from app.models.task import Task
from app.models.user import User
from app.services import live_service
from app.services.profit_service import india_today


@pytest.fixture
def staff(db):
    """Factory: staff("worker", boss=u) -> (user, auth headers); a real login token."""

    def make(role="worker", boss=None, name=None):
        uid = uuid.uuid4().hex[:8]
        u = User(
            username=f"task_{uid}",
            email=f"task_{uid}@example.com",
            full_name=name,
            password_hash="x",
            role=role,
            is_active=True,
            reports_to_id=boss.id if boss else None,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        token = create_access_token({"sub": str(u.id)})
        return u, {"Authorization": f"Bearer {token}"}

    return make


@pytest.fixture
def shop(staff):
    """owner > manager > achari > worker, and a second manager with their own worker."""
    owner = staff("owner")
    manager = staff("manager", boss=owner[0])
    achari = staff("achari", boss=manager[0])
    worker = staff("worker", boss=achari[0])
    other = staff("manager", boss=owner[0])
    stranger = staff("worker", boss=other[0])
    return {
        "owner": owner,
        "manager": manager,
        "achari": achari,
        "worker": worker,
        "other": other,
        "stranger": stranger,
    }


def make(client, h, **body):
    body.setdefault("title", f"Polish doors {uuid.uuid4().hex[:6]}")
    r = client.post("/tasks", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def board(client, h, **params):
    r = client.get("/tasks/board", headers=h, params=params)
    assert r.status_code == 200, r.text
    return {c["status"]: c["cards"] for c in r.json()["columns"]}


def cards(client, h, **params):
    return {c["id"]: c for col in board(client, h, **params).values() for c in col}


def patch(client, h, task, **body):
    return client.patch(f"/tasks/{task['id']}", headers=h, json=body)


# ------------------------------------------------------------------ giving work
def test_a_task_is_mine_unless_i_give_it_to_someone(client, shop):
    worker, h = shop["worker"]

    t = make(client, h, title="Sharpen chisels")

    assert t["assignee_id"] == str(worker.id) and t["created_by"] == str(worker.id)
    assert t["status"] == "todo" and t["priority"] == "normal"
    assert t["number"].startswith("T-")


def test_a_manager_gives_work_to_anyone_under_them_at_any_depth(client, shop):
    worker, _ = shop["worker"]

    t = make(client, shop["manager"][1], assignee_id=str(worker.id))

    assert t["assignee_id"] == str(worker.id)


def test_nobody_gives_work_up_or_sideways(client, shop):
    for who, target in (
        ("worker", "achari"),
        ("manager", "stranger"),
        ("achari", "manager"),
    ):
        r = client.post(
            "/tasks",
            headers=shop[who][1],
            json={"title": "x", "assignee_id": str(shop[target][0].id)},
        )
        assert r.status_code == 403, (who, target)


def test_the_owner_gives_work_to_anyone(client, shop):
    make(client, shop["owner"][1], assignee_id=str(shop["stranger"][0].id))


def test_an_unassigned_task_waits_in_the_backlog(client, shop):
    t = make(client, shop["manager"][1], assignee_id=None)

    assert t["assignee_id"] is None
    assert t["id"] in cards(client, shop["manager"][1])
    assert t["id"] in cards(client, shop["owner"][1])
    assert t["id"] not in cards(client, shop["worker"][1])


def test_the_accountant_has_no_board_and_gets_no_tasks(client, shop, staff):
    accountant, h = staff("accountant", boss=shop["owner"][0])

    assert client.get("/tasks/board", headers=h).status_code == 403
    r = client.post(
        "/tasks",
        headers=shop["owner"][1],
        json={"title": "x", "assignee_id": str(accountant.id)},
    )
    assert r.status_code == 400


def test_a_title_is_needed(client, shop):
    r = client.post("/tasks", headers=shop["worker"][1], json={"title": "   "})

    assert r.status_code == 422


# ------------------------------------------------------------------ who sees what
def test_work_is_seen_by_the_person_and_everyone_above_them_only(client, shop):
    t = make(client, shop["achari"][1], assignee_id=str(shop["worker"][0].id))

    for who in ("worker", "achari", "manager", "owner"):
        assert t["id"] in cards(client, shop[who][1]), who
    for who in ("other", "stranger"):
        assert t["id"] not in cards(client, shop[who][1]), who
        r = client.get(f"/tasks/{t['id']}", headers=shop[who][1])
        assert r.status_code == 404, who
        assert patch(client, shop[who][1], t, status="done").status_code == 404, who


def test_the_board_can_be_narrowed_to_one_person_or_one_team(client, shop):
    owner = shop["owner"][1]
    mine = make(client, owner, assignee_id=str(shop["worker"][0].id))
    lead = make(client, owner, assignee_id=str(shop["manager"][0].id))
    theirs = make(client, owner, assignee_id=str(shop["stranger"][0].id))

    one = cards(client, owner, person=str(shop["worker"][0].id))
    team = cards(client, owner, team=str(shop["manager"][0].id))

    assert set(one) == {mine["id"]}
    assert {mine["id"], lead["id"]} <= set(team) and theirs["id"] not in team


def test_i_cannot_narrow_to_somebody_who_is_not_under_me(client, shop):
    for key in ("person", "team"):
        r = client.get(
            "/tasks/board",
            headers=shop["manager"][1],
            params={key: str(shop["stranger"][0].id)},
        )
        assert r.status_code == 403, key


# ------------------------------------------------------------------ moving cards
def test_the_assignee_moves_the_card_but_does_not_rewrite_it(client, shop):
    t = make(client, shop["manager"][1], assignee_id=str(shop["worker"][0].id))
    h = shop["worker"][1]

    assert patch(client, h, t, status="in_progress").status_code == 200
    for change in ({"title": "Easier job"}, {"due_date": "2030-01-01"},
                   {"assignee_id": None}, {"priority": "low"}):  # fmt: skip
        assert patch(client, h, t, **change).status_code == 403, change
    done = patch(client, h, t, status="done").json()
    assert done["status"] == "done" and done["completed_at"]
    again = patch(client, h, t, status="todo").json()
    assert again["completed_at"] is None


def test_only_whoever_may_change_a_task_may_cancel_or_revive_it(client, shop):
    t = make(client, shop["manager"][1], assignee_id=str(shop["worker"][0].id))
    h = shop["worker"][1]

    assert patch(client, h, t, status="cancelled").status_code == 403
    patch(client, shop["manager"][1], t, status="cancelled")
    assert patch(client, h, t, status="todo").status_code == 403


def test_a_manager_above_the_assignee_may_change_it(client, shop):
    t = make(client, shop["achari"][1], assignee_id=str(shop["worker"][0].id))

    r = patch(client, shop["manager"][1], t, title="New title", priority="urgent")

    assert r.status_code == 200, r.text
    assert r.json()["title"] == "New title" and r.json()["priority"] == "urgent"


def test_reassigning_follows_the_same_rule_as_giving(client, shop):
    t = make(client, shop["manager"][1], assignee_id=str(shop["worker"][0].id))

    bad = patch(client, shop["manager"][1], t, assignee_id=str(shop["stranger"][0].id))
    good = patch(client, shop["manager"][1], t, assignee_id=str(shop["achari"][0].id))

    assert bad.status_code == 403 and good.status_code == 200


def test_blocked_needs_a_reason_and_forgets_it_afterwards(client, shop):
    h = shop["worker"][1]
    t = make(client, h)

    assert patch(client, h, t, status="blocked").status_code == 400
    r = patch(client, h, t, status="blocked", blocked_reason="No teak")
    assert r.json()["blocked_reason"] == "No teak"
    assert patch(client, h, t, status="in_progress").json()["blocked_reason"] is None


@pytest.mark.parametrize(
    "change",
    [{"title": None}, {"status": None}, {"priority": None}, {"status": "lost"}],
)
def test_a_change_cannot_empty_a_needed_field(client, shop, change):
    h = shop["worker"][1]
    t = make(client, h)

    assert patch(client, h, t, **change).status_code == 422


def test_a_cancelled_task_leaves_the_board(client, shop):
    h = shop["worker"][1]
    t = make(client, h)

    assert patch(client, h, t, status="cancelled").status_code == 200

    assert t["id"] not in cards(client, h)


def test_finished_work_drops_off_after_a_while(client, shop, db):
    h = shop["worker"][1]
    t = make(client, h)
    patch(client, h, t, status="done")
    row = db.get(Task, uuid.UUID(t["id"]))
    row.completed_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=20
    )
    db.commit()

    assert t["id"] not in cards(client, h)
    assert t["id"] in cards(client, h, done_days=30)


def test_urgent_and_early_work_comes_first_and_late_work_is_flagged(client, shop):
    h = shop["worker"][1]
    late = make(client, h, due_date=str(india_today() - timedelta(days=1)))
    soon = make(client, h, due_date=str(india_today() + timedelta(days=1)))
    someday = make(client, h)
    urgent = make(client, h, priority="urgent")

    column = board(client, h)["todo"]

    assert [c["id"] for c in column] == [
        urgent["id"], late["id"], soon["id"], someday["id"]
    ]  # fmt: skip
    flags = {c["id"]: c["overdue"] for c in column}
    assert flags[late["id"]] and not flags[soon["id"]] and not flags[someday["id"]]


# ------------------------------------------------------------------ history
def test_the_task_remembers_who_did_what(client, shop):
    t = make(client, shop["manager"][1], assignee_id=str(shop["worker"][0].id))
    h = shop["worker"][1]
    patch(client, h, t, status="in_progress")
    r = client.post(f"/tasks/{t['id']}/comments", headers=h, json={"note": "Half way"})
    assert r.status_code == 201, r.text

    history = client.get(f"/tasks/{t['id']}", headers=h).json()["history"]

    assert [e["kind"] for e in history] == ["created", "status", "comment"]
    assert history[1]["from_status"] == "todo"
    assert history[1]["to_status"] == "in_progress"
    assert history[2]["note"] == "Half way"
    assert history[2]["actor_id"] == str(shop["worker"][0].id)


def test_saving_the_same_values_adds_nothing(client, shop):
    h = shop["worker"][1]
    t = make(client, h)

    patch(client, h, t, status="todo", title=t["title"])

    history = client.get(f"/tasks/{t['id']}", headers=h).json()["history"]
    assert [e["kind"] for e in history] == ["created"]


def test_a_stranger_cannot_comment(client, shop):
    t = make(client, shop["worker"][1])

    r = client.post(
        f"/tasks/{t['id']}/comments", headers=shop["stranger"][1], json={"note": "hi"}
    )

    assert r.status_code == 404


# ------------------------------------------------------------------ workshop jobs
def job(db, creator, supervisor=None, workers=(), status="pending", removed=()):
    j = ProductionJob(
        job_number=f"JOB-T{uuid.uuid4().hex[:8]}",
        custom_desc="Temple door",
        status=status,
        created_by=creator.id,
        assigned_to=supervisor.id if supervisor else None,
        completed_at=(
            datetime.now(timezone.utc).replace(tzinfo=None)
            if status == "completed"
            else None
        ),
    )
    db.add(j)
    db.flush()
    for w in workers:
        db.add(JobWorkerAssignment(job_id=j.id, worker_id=w.id))
    for w in removed:
        db.add(
            JobWorkerAssignment(
                job_id=j.id, worker_id=w.id, removed_at=datetime.now(timezone.utc)
            )
        )
    db.commit()
    return str(j.id)


@pytest.mark.parametrize(
    "status,column",
    [("pending", "todo"), ("in_progress", "in_progress"), ("completed", "done")],
)
def test_a_workshop_job_shows_in_the_matching_column(client, shop, db, status, column):
    owner, worker = shop["owner"][0], shop["worker"][0]
    j = job(db, owner, workers=[worker], status=status)

    found = {c["id"]: c for c in board(client, shop["worker"][1])[column]}

    card = found[j]
    assert card["kind"] == "job" and card["title"] == "Temple door"
    assert card["number"].startswith("JOB-")
    assert [p["id"] for p in card["people"]] == [str(worker.id)]


def test_jobs_follow_the_same_visibility_and_cancelled_ones_stay_off(client, shop, db):
    owner, achari = shop["owner"][0], shop["achari"][0]
    live = job(db, owner, supervisor=achari)
    gone = job(db, owner, supervisor=achari, status="cancelled")
    left = job(db, owner, removed=[shop["worker"][0]])

    manager = cards(client, shop["manager"][1])

    assert live in manager and gone not in manager and left not in manager
    assert live not in cards(client, shop["other"][1])
    assert left in cards(client, shop["owner"][1])  # nobody on it: the owner still sees


def test_a_job_card_is_not_a_task(client, shop, db):
    j = job(db, shop["owner"][0], workers=[shop["worker"][0]])

    r = client.patch(f"/tasks/{j}", headers=shop["owner"][1], json={"status": "done"})

    assert r.status_code == 404


# ------------------------------------------------------------------ how the team stands
def test_the_summary_counts_each_persons_work(client, shop, db):
    worker, h = shop["worker"]
    make(client, h)
    make(client, h, due_date=str(india_today() - timedelta(days=2)))
    t = make(client, h)
    patch(client, h, t, status="blocked", blocked_reason="Waiting")
    d = make(client, h)
    patch(client, h, d, status="done")
    job(db, shop["owner"][0], workers=[worker], status="in_progress")

    r = client.get("/tasks/summary", headers=shop["manager"][1])

    assert r.status_code == 200, r.text
    rows = {x["user_id"]: x for x in r.json()}
    assert str(shop["stranger"][0].id) not in rows
    assert str(shop["manager"][0].id) not in rows
    mine = rows[str(worker.id)]
    assert mine["reports_to_id"] == str(shop["achari"][0].id)
    assert (mine["todo"], mine["in_progress"], mine["blocked"], mine["review"]) == (
        2, 1, 1, 0
    )  # fmt: skip
    assert mine["overdue"] == 1 and mine["done_last_7_days"] == 1
    assert rows[str(shop["achari"][0].id)]["todo"] == 0


def test_someone_with_no_team_has_an_empty_summary(client, shop):
    assert client.get("/tasks/summary", headers=shop["worker"][1]).json() == []


# ------------------------------------------------------------------ being told
def told(client, h, since, task):
    r = client.get("/notifications", headers=h, params={"since": since})
    assert r.status_code == 200, r.text
    return [x["kind"] for x in r.json()["items"] if x["target_id"] == task["id"]]


def test_people_are_told_what_others_did_to_their_work(client, shop):
    since = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    boss, h = shop["manager"][1], shop["worker"][1]

    t = make(client, boss, assignee_id=str(shop["worker"][0].id))
    patch(client, h, t, status="blocked", blocked_reason="No teak")
    client.post(f"/tasks/{t['id']}/comments", headers=boss, json={"note": "Ordering"})

    assert told(client, h, since, t) == ["task_assigned", "task_comment"]
    assert told(client, boss, since, t) == ["task_blocked"]
    assert told(client, shop["achari"][1], since, t) == ["task_blocked"]  # direct boss
    assert told(client, shop["stranger"][1], since, t) == []


def test_review_and_done_are_told_to_whoever_gave_the_work(client, shop):
    since = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    boss, h = shop["manager"][1], shop["worker"][1]
    t = make(client, boss, assignee_id=str(shop["worker"][0].id))

    patch(client, h, t, status="review")
    patch(client, h, t, status="done")

    assert told(client, boss, since, t) == ["task_review", "task_done"]


def test_my_own_changes_are_not_news_to_me(client, shop):
    since = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    h = shop["manager"][1]
    t = make(client, h)
    patch(client, h, t, status="done")

    assert told(client, h, since, t) == []


def test_open_screens_hear_that_tasks_changed(db, shop):
    assert "tasks" in live_service.allowed_topics(db, shop["worker"][0])
    assert live_service.TOPICS["tasks"][1] == ("tasks", "task_events")
