import uuid

import pytest

from app.db.deps import get_current_user
from app.iam import defaults, evaluator
from app.iam.actions import ACTIONS
from app.main import app
from app.models.enums import UserRole
from app.models.user import User

# What finance/api.py allowed before the move to permissions.
LEGACY_FINANCE = {
    "finance:ledger:read": {"owner", "manager", "accountant"},
    "finance:balance_sheet:read": {"owner", "accountant"},
    "finance:ledger:write": {"owner"},
}


def stmts(role):
    return [(s, None) for s in defaults.SYSTEM_ROLES[role][1]]


def may(table, role, action):
    """What the table says, plus what the accountant / CA may look at."""
    if role == "accountant" and action in defaults.ACCOUNTANT_VIEW:
        return True
    return role in table[action]


# Old PAYMASTERS / attendance lists: payroll = owner+manager, attendance desk = +sales,
# edit and GPS marking = owner+manager, marking yourself = owner.
OM = {"owner", "manager"}
LEGACY_WORK = {
    **{
        a: OM
        for a in (
            "payroll:summary:read",
            "payroll:entry:write",
            "payroll:advance:write",
            "payroll:payment:create",
            "payroll:records:read_all",
            "attendance:record:edit",
            "attendance:presence:mark",
        )
    },
    "payroll:payment:void": {"owner"},
    "payroll:advance:void": {"owner"},
    "attendance:record:write": OM | {"sales"},
    "attendance:record:read_all": OM | {"sales"},
    "attendance:presence:mark_self": {"owner"},
    # sync: pulling your own attendance was open to every role except the accountant
    "attendance:record:read_own": {
        "owner",
        "manager",
        "sales",
        "achari",
        "worker",
        "artisan",
    },
}


# Old lists: sales desk = owner+manager+sales; bosses-only = owner+manager; owner-only = owner.
OMS = OM | {"sales"}
LEGACY_SALES = {
    **{
        a: OMS
        for a in (
            "sales:sale:create",
            "sales:sale:read",
            "sales:order:create",
            "sales:order:read",
            "sales:order:payment_add",
            "sales:order:invoice",
            "sales:invoice:read",
            "sales:credit_note:read",
            "sales:payment:add",
            "sales:customer:read",
            "sales:customer:write",
            "purchases:purchase:read",
        )
    },
    **{
        a: OM
        for a in (
            "sales:sale:edit",
            "sales:sale:return",
            "sales:payment:void",
            "sales:order:update",
            "sales:order:delete",
            "sales:customer:delete",
            "purchases:purchase:create",
            "purchases:purchase:confirm",
            "purchases:purchase:cancel",
        )
    },
    "sales:sale:delete": {"owner"},
    "sales:order:payment_edit": {"owner"},
    "sales:order:payment_void": {"owner"},
}


@pytest.mark.parametrize("action", LEGACY_SALES)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_sales_and_purchases_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_SALES, role, action)


# Production and inventory. OMA = owner+manager+achari; items are readable by all but the accountant.
OMA = OM | {"achari"}
LEGACY_FLOOR = {
    **{
        a: OM
        for a in (
            "production:job:create",
            "production:job:assign",
            "production:job:run",
            "production:job:cancel",
            "items:cost:read",
            "items:item:write",
            "items:stock:adjust",
            "inventory:raw_material:read",
            "inventory:raw_material:write",
            "inventory:raw_material:adjust",
            "inventory:stock_location:transfer",
            "inventory:master:read",
            "inventory:master:write",
            "machines:machine:read",
            "machines:machine:write",
            "machines:tool:manage",
        )
    },
    **{a: OMA for a in ("production:job:read", "bom:entry:read", "machines:tool:view")},
    "bom:entry:write": {"owner", "achari"},
    "items:item:read": {"owner", "manager", "sales", "achari", "worker", "artisan"},
    "inventory:stock_location:view": OMS,
    "inventory:raw_material:delete": {"owner"},
    "inventory:supplier:delete": {"owner"},
    "plants:plant_unit:write": {"owner"},
}


@pytest.mark.parametrize("action", LEGACY_FLOOR)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_production_and_inventory_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_FLOOR, role, action)


# 3D Lab, restoration, scans, expenses, assets. LAB_VIEW = every role but sales/accountant.
LEGACY_LAB = {
    "lab:part:read": {"owner", "manager", "achari", "worker", "artisan"},
    "lab:part:edit": OM,
    "restoration:project:access": {"owner", "artisan"},
    "restoration:cost:read": {"owner"},
    "restoration:project:delete": {"owner"},
    "scans:job:work": OM | {"artisan"},
    "scans:job:process": OM,
    "expenses:expense:read": {"owner"},  # and the accountant, see may()
    "expenses:expense:write": OM,
    "expenses:expense:void": {"owner"},
    "assets:file:read": OM | {"artisan"},
    "assets:file:read_all": OM,
    "assets:file:write": OM,
}


@pytest.mark.parametrize("action", LEGACY_LAB)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_lab_restoration_scans_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_LAB, role, action)


# Letters, budgets, reports, dashboard.
LEGACY_DOCS = {
    "letters:quotation:issue": OMS,
    "letters:order_confirmation:issue": OMS,
    "letters:purchase_receipt:issue": OM,
    "letters:purchase_order:issue": OM,
    "letters:completion_certificate:issue": {"owner"},
    "letters:profile:write": {"owner"},
    "sales:online_payments:manage": {"owner"},
    "system:sms:manage": {"owner"},
    "system:settings:manage": {"owner"},
    "letters:terms:write": OM,
    "letters:letter:void": {"owner"},
    "letters:letter:delete": {"owner"},
    "budgets:budget:read": OM,
    "budgets:budget:write": {"owner"},
    "reports:report:read": OM,
    "reports:dashboard:read": OM,
}


@pytest.mark.parametrize("action", LEGACY_DOCS)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_letters_budgets_reports_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_DOCS, role, action)


def test_letter_kinds_match_the_registered_issue_actions():
    from app.models.letter import KINDS

    assert {f"letters:{k}:issue" for k in KINDS} <= set(ACTIONS)


# People, comments, site.
LEGACY_PEOPLE = {
    "access:reader:manage": {"owner"},  # new, owner only
    "people:user:read": OMS,
    "people:user:read_pay": OM,
    "people:signature:write": OM,
    "people:user:create": {"owner"},
    "people:user:update": {"owner"},
    "people:user:reset_password": {"owner"},
    "people:user:invite": {"owner"},
    "comments:comment:review": OM,
    "site:content:manage": OM,
    "site:journal:write": OM,
    "site:journal:publish": {"owner"},
    "site:stats:read": OM,
}


# HR: leave, shifts, holidays, wage history, staff documents (new, so no old lists).
EVERYONE = {r.value for r in UserRole}
HR_TABLE = {
    "leave:request:create": EVERYONE,
    "leave:request:read_all": OM,
    "leave:request:approve": OM,
    "leave:balance:read_all": OM,
    "leave:type:manage": {"owner"},
    "shifts:shift:manage": OM,
    "holidays:holiday:manage": OM,
    "people:wage:history_read": OM,
    "people:wage:history_write": {"owner"},
    "people:user:read_documents": OM,
    "people:user:write_documents": {"owner"},
    "people:user:offboard": {"owner"},
    "letters:offer_letter:issue": {"owner"},
    "letters:payslip:issue": OM,
    "letters:experience_letter:issue": {"owner"},
    "letters:appointment_letter:issue": {"owner"},
    "letters:salary_certificate:issue": {"owner"},
    "letters:salary_revision:issue": {"owner"},
    "letters:warning_letter:issue": {"owner"},
    "letters:registration_details:issue": {"owner"},
    "letters:resignation_acceptance:issue": {"owner"},
    "letters:exit_checklist:issue": {"owner"},
    "letters:final_settlement:issue": {"owner"},
    "people:user:id_card": OM,
    "safety:incident:read": OM,
    "safety:incident:write": OM,
}


@pytest.mark.parametrize("action", HR_TABLE)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_hr_actions_follow_the_contract(role, action):
    assert evaluator.decide(stmts(role), action) == may(HR_TABLE, role, action)


@pytest.mark.parametrize("action", LEGACY_PEOPLE)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_people_comments_site_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_PEOPLE, role, action)


@pytest.mark.parametrize("action", LEGACY_WORK)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_payroll_and_attendance_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_WORK, role, action)


@pytest.mark.parametrize("action", LEGACY_FINANCE)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_finance_parity_with_old_role_lists(role, action):
    assert evaluator.decide(stmts(role), action) == may(LEGACY_FINANCE, role, action)


def test_every_system_role_document_is_valid():
    for _, (_, s) in defaults.SYSTEM_ROLES.items():
        evaluator.validate_document(defaults.document(s))
    assert set(defaults.SYSTEM_ROLES) == {r.value for r in UserRole}


def test_deny_beats_allow_and_default_is_deny():
    s = [
        ({"effect": "Allow", "actions": ["finance:*"], "resources": ["*"]}, None),
        (
            {"effect": "Deny", "actions": ["finance:ledger:write"], "resources": ["*"]},
            None,
        ),
    ]
    assert evaluator.decide(s, "finance:ledger:read")
    assert not evaluator.decide(s, "finance:ledger:write")
    assert not evaluator.decide(s, "iam:role:read")


def test_plant_scoped_grant_only_applies_at_that_plant():
    s = [({"effect": "Allow", "actions": ["finance:ledger:read"]}, "p1")]
    assert evaluator.decide(s, "finance:ledger:read", ctx={"plant_unit_id": "p1"})
    assert not evaluator.decide(s, "finance:ledger:read", ctx={"plant_unit_id": "p2"})
    assert not evaluator.decide(s, "finance:ledger:read")


def test_self_condition():
    s = [
        (
            {
                "effect": "Allow",
                "actions": ["finance:ledger:read"],
                "condition": {"self": True},
            },
            None,
        )
    ]
    assert evaluator.decide(s, "finance:ledger:read", ctx={"user_id": 1, "owner_id": 1})
    assert not evaluator.decide(
        s, "finance:ledger:read", ctx={"user_id": 1, "owner_id": 2}
    )


def test_validation_rejects_junk():
    for doc in (
        {"version": 1, "statements": [{"effect": "Maybe", "actions": ["*"]}]},
        {"version": 1, "statements": [{"effect": "Allow", "actions": ["nope:x:y"]}]},
        {
            "version": 1,
            "statements": [
                {"effect": "Allow", "actions": ["*"], "condition": {"x": 1}}
            ],
        },
        {"version": 2, "statements": []},
    ):
        with pytest.raises(ValueError):
            evaluator.validate_document(doc)


def test_cannot_grant_what_you_do_not_hold():
    doc = defaults.document(
        [{"effect": "Allow", "actions": ["finance:*"], "resources": ["*"]}]
    )
    assert evaluator.can_grant(stmts("owner"), doc) == []
    assert "finance:ledger:write" in evaluator.can_grant(stmts("manager"), doc)


# ---- API (needs the test database, like the rest of the suite) ----


@pytest.fixture(autouse=True)
def seeded(db):
    from app.iam.service import ensure_system_roles

    ensure_system_roles(db)


def make_user(db, role):
    u = User(
        username=f"{role}_{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        password_hash="x",
        role=role,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def act_as(user):
    app.dependency_overrides[get_current_user] = lambda: user


def test_finance_endpoint_follows_role(client, db):
    act_as(make_user(db, "accountant"))
    assert client.get("/finance/accounts").status_code == 200
    act_as(make_user(db, "worker"))
    assert client.get("/finance/accounts").status_code == 403


def test_manager_makes_a_role_within_own_rights_only(client, db):
    act_as(make_user(db, "manager"))
    ok = client.post("/iam/policies", json={
        "name": "read-books",
        "document": defaults.document(
            [{"effect": "Allow", "actions": ["finance:ledger:read"], "resources": ["*"]}]
        ),
    })  # fmt: skip
    assert ok.status_code == 201, ok.text
    too_much = client.post("/iam/policies", json={
        "name": "write-books",
        "document": defaults.document(
            [{"effect": "Allow", "actions": ["finance:ledger:write"], "resources": ["*"]}]
        ),
    })  # fmt: skip
    assert too_much.status_code == 403
    role = client.post(
        "/iam/roles", json={"label": "Book Reader", "policy_ids": [ok.json()["id"]]}
    )
    assert role.status_code == 201 and role.json()["key"] == "book_reader"


def test_extra_role_grants_and_session_ends(client, db):
    boss = make_user(db, "owner")
    person = make_user(db, "worker")
    act_as(boss)
    assert client.get("/iam/me").json()["allowed"] == list(ACTIONS)
    r = client.put(f"/iam/users/{person.id}/roles", json=[{"role_key": "accountant"}])
    assert r.status_code == 200, r.text
    db.refresh(person)
    assert person.token_version == 1
    act_as(person)
    assert client.get("/finance/accounts").status_code == 200
    assert "finance:ledger:write" not in client.get("/iam/me").json()["allowed"]


def test_a_persons_extra_roles_can_be_read_back(client, db):
    boss = make_user(db, "owner")
    person = make_user(db, "worker")
    act_as(boss)
    assert client.get(f"/iam/users/{person.id}/roles").json()["roles"] == []
    client.put(
        f"/iam/users/{person.id}/roles",
        json=[{"role_key": "accountant"}, {"role_key": "manager"}],
    )
    got = client.get(f"/iam/users/{person.id}/roles")
    assert got.status_code == 200, got.text
    assert [r["role_key"] for r in got.json()["roles"]] == ["accountant", "manager"]
    assert all(r["plant_unit_id"] is None for r in got.json()["roles"])
    assert got.json()["user_id"] == str(person.id)


def test_reading_extra_roles_needs_the_right_to_assign_them(client, db):
    boss = make_user(db, "owner")
    person = make_user(db, "worker")
    act_as(make_user(db, "sales"))
    assert client.get(f"/iam/users/{person.id}/roles").status_code == 403
    act_as(boss)
    assert client.get(f"/iam/users/{uuid.uuid4()}/roles").status_code == 404


def test_owner_role_is_locked_and_simulator_works(client, db):
    boss = make_user(db, "owner")
    act_as(boss)
    roles = {r["key"]: r for r in client.get("/iam/roles").json()}
    assert client.delete(f"/iam/roles/{roles['owner']['id']}").status_code == 403
    assert (
        client.put(
            f"/iam/roles/{roles['owner']['id']}", json={"label": "x", "policy_ids": []}
        ).status_code
        == 403
    )
    acct = make_user(db, "accountant")
    sim = client.post(
        "/iam/simulate",
        json={"user_id": str(acct.id), "action": "finance:ledger:write"},
    )
    assert sim.json() == {"allowed": False}


def test_payroll_endpoints_follow_role_and_workers_see_only_their_own(client, db):
    act_as(make_user(db, "sales"))
    assert client.get("/payroll/summary").status_code == 403
    assert client.get("/attendance/all").status_code == 200
    act_as(make_user(db, "manager"))
    assert client.get("/payroll/summary").status_code == 200
    me = make_user(db, "worker")
    act_as(me)
    assert client.get("/payroll/summary").status_code == 403
    assert client.get("/attendance/all").status_code == 403
    assert client.get(f"/payroll/payments?user_id={uuid.uuid4()}").status_code == 200


def test_sales_and_purchases_endpoints_follow_role(client, db):
    act_as(make_user(db, "sales"))
    assert client.get("/sales/").status_code == 200
    assert client.get("/orders/").status_code == 200
    assert client.get("/purchases/").status_code == 200  # sales could always list
    assert client.post("/purchases/", json={}).status_code == 403  # but not create
    assert client.delete(f"/sales/{uuid.uuid4()}").status_code == 403
    act_as(make_user(db, "worker"))
    assert client.get("/sales/").status_code == 403
    assert client.get("/customers/").status_code == 403
    assert client.get("/invoices/").status_code == 403


# New with the till: the sales desk opens and closes its own; the manager runs the rest.
POS_TABLE = {
    "pos:till:open": {"owner", "manager", "sales"},
    "pos:till:cash_move": {"owner", "manager"},
    "pos:till:manage": {"owner", "manager"},
}


# Timber depot: the manager runs it, the achari (carpenter) can look.
TIMBER_TABLE = {
    "timber:lot:read": {"owner", "manager", "achari"},
    "timber:lot:receive": {"owner", "manager"},
    "timber:lot:move": {"owner", "manager"},
    "timber:lot:issue": {"owner", "manager"},
    "timber:master:write": {"owner", "manager"},
}


@pytest.mark.parametrize("action", TIMBER_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_timber_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(TIMBER_TABLE, role, action)


# Demolition contracts: the owner records them.
DEMOLITION_TABLE = {
    a: {"owner"}
    for a in (
        "demolition:building:read",
        "demolition:building:write",
        "demolition:money:write",
        "demolition:building:delete",
        "demolition:agreement:approve",
    )
}


@pytest.mark.parametrize("action", DEMOLITION_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_demolition_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(DEMOLITION_TABLE, role, action)


# Casual labour: whoever runs the day's work.
LABOUR_TABLE = {
    a: {"owner", "manager"}
    for a in (
        "labour:casual:read",
        "labour:casual:mark",
        "labour:casual:write",
        "labour:casual:pay",
    )
}


@pytest.mark.parametrize("action", LABOUR_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_labour_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(LABOUR_TABLE, role, action)


# The activity log is the owner's alone.
ACTIVITY_TABLE = {
    "activity:log:read": {"owner"},
    "activity:device:write": {"owner"},
}


@pytest.mark.parametrize("action", ACTIVITY_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_activity_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(ACTIVITY_TABLE, role, action)


# Statutory pay: salary figures are paymaster territory, as payroll is.
STATUTORY_TABLE = {
    "statutory:payroll:read": {"owner", "manager"},
    "statutory:structure:write": {"owner", "manager"},
    "statutory:rates:write": {"owner"},
}


@pytest.mark.parametrize("action", STATUTORY_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_statutory_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(STATUTORY_TABLE, role, action)


@pytest.mark.parametrize("action", POS_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_till_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(POS_TABLE, role, action)


# Estimates show costs and profit: not for the sales desk.
ESTIMATE_TABLE = {
    "sales:estimate:read": {"owner", "manager"},
    "sales:estimate:write": {"owner", "manager"},
}


@pytest.mark.parametrize("action", ESTIMATE_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_estimate_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(ESTIMATE_TABLE, role, action)


# The task board: everyone who does the shop's work (new, so no old list).
TASK_TABLE = {"tasks:task:work": EVERYONE - {"accountant"}}


@pytest.mark.parametrize("action", TASK_TABLE)
@pytest.mark.parametrize("role", [r.value for r in UserRole])
def test_task_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(TASK_TABLE, role, action)


# The Google Drive backup is the owner's alone.
BACKUP_TABLE = {"system:backup:read": {"owner"}, "system:backup:run": {"owner"}}


@pytest.mark.parametrize("action", BACKUP_TABLE)
@pytest.mark.parametrize("role", sorted(defaults.SYSTEM_ROLES))
def test_backup_actions_follow_the_role(role, action):
    assert evaluator.decide(stmts(role), action) == may(BACKUP_TABLE, role, action)


def test_every_registered_action_is_covered_by_a_parity_table():
    tables = {
        **BACKUP_TABLE,
        **ESTIMATE_TABLE,
        **TASK_TABLE,
        **POS_TABLE,
        **STATUTORY_TABLE,
        **ACTIVITY_TABLE,
        **LABOUR_TABLE,
        **DEMOLITION_TABLE,
        **TIMBER_TABLE,
        **LEGACY_FINANCE,
        **LEGACY_WORK,
        **LEGACY_SALES,
        **LEGACY_FLOOR,
        **LEGACY_LAB,
        **LEGACY_DOCS,
        **LEGACY_PEOPLE,
        **HR_TABLE,
    }
    skip = {a for a in ACTIONS if a.startswith("iam:")}
    assert set(ACTIONS) - skip == set(tables)


def test_items_hide_cost_without_the_cost_permission(client, db):
    from decimal import Decimal

    from app.models.item import Item

    item = Item(
        name="Chair",
        sku=f"CH-{uuid.uuid4().hex[:6]}",
        selling_price=Decimal("10"),
        purchase_price=Decimal("4"),
        production_cost=Decimal("3"),
        current_stock=1,
    )
    db.add(item)
    db.commit()
    act_as(make_user(db, "worker"))
    row = client.get(f"/items/{item.id}").json()
    assert Decimal(str(row["purchase_price"])) == 0
    act_as(make_user(db, "manager"))
    assert Decimal(str(client.get(f"/items/{item.id}").json()["purchase_price"])) == 4
    act_as(make_user(db, "accountant"))  # the CA checks stock value, so sees cost
    assert Decimal(str(client.get(f"/items/{item.id}").json()["purchase_price"])) == 4
    db.delete(item)  # the shared test database keeps rows between tests
    db.commit()


def test_a_custom_role_is_honoured_by_offline_sync(client, db):
    from decimal import Decimal

    from app.models.item import Item

    item = Item(
        sku=f"SY-{uuid.uuid4().hex[:6]}",
        name="Sync chair",
        selling_price=Decimal("10"),
        purchase_price=Decimal("4"),
        production_cost=Decimal("3"),
        current_stock=1,
    )
    db.add(item)
    db.commit()
    since = "2000-01-01T00:00:00"
    clerk = make_user(db, "accountant")
    clerk.role = "nobody"  # a role with no rights gets no items through sync
    db.commit()
    act_as(clerk)
    assert client.get("/sync/pull", params={"last_sync": since}).json()["items"] == []
    act_as(make_user(db, "owner"))
    doc = defaults.document(
        [{"effect": "Allow", "actions": ["items:item:read"], "resources": ["*"]}]
    )
    pol = client.post("/iam/policies", json={"name": "see-items", "document": doc})
    role = client.post(
        "/iam/roles", json={"label": "Item Viewer", "policy_ids": [pol.json()["id"]]}
    )
    assert role.status_code == 201, role.text
    r = client.put(f"/iam/users/{clerk.id}/roles", json=[{"role_key": "item_viewer"}])
    assert r.status_code == 200, r.text
    act_as(clerk)
    rows = client.get("/sync/pull", params={"last_sync": since}).json()["items"]
    mine = [i for i in rows if i["sku"] == item.sku]
    assert mine and Decimal(str(mine[0]["purchase_price"])) == 0  # cost still hidden
    db.delete(item)  # the shared test database keeps rows between tests
    db.commit()


def test_a_custom_role_can_be_given_as_the_main_role_but_not_above_your_own(client, db):
    boss = make_user(db, "owner")
    act_as(boss)
    doc = defaults.document(
        [{"effect": "Allow", "actions": ["finance:ledger:read"], "resources": ["*"]}]
    )
    pol = client.post(
        "/iam/policies", json={"name": "books-only", "document": doc}
    ).json()
    r = client.post(
        "/iam/roles", json={"label": "Bookkeeper", "policy_ids": [pol["id"]]}
    )
    assert r.status_code == 201, r.text
    person = make_user(db, "worker")
    ok = client.patch(f"/auth/users/{person.id}", json={"role": "bookkeeper"})
    assert ok.status_code == 200, ok.text
    assert (
        client.patch(f"/auth/users/{person.id}", json={"role": "nonsense"}).status_code
        == 422
    )
    # someone who may update people but holds less than the owner cannot make an owner
    mgr_doc = defaults.document(
        [{"effect": "Allow", "actions": ["people:user:update"], "resources": ["*"]}]
    )
    p2 = client.post("/iam/policies", json={"name": "hr", "document": mgr_doc}).json()
    client.post("/iam/roles", json={"label": "HR Clerk", "policy_ids": [p2["id"]]})
    clerk = make_user(db, "hr_clerk")
    act_as(clerk)
    assert (
        client.patch(f"/auth/users/{person.id}", json={"role": "owner"}).status_code
        == 403
    )
    assert (
        client.patch(f"/auth/users/{boss.id}", json={"full_name": "x"}).status_code
        == 403
    )
