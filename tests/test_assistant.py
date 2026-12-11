"""The AI assistant: the model is scripted, everything else (routes, roles, tokens) is real."""

import json
import re
import uuid

import pytest

from app.api import assistant as assistant_api
from app.assistant import service
from app.assistant import tools as T
from app.core.security import create_access_token
from app.db.deps import get_current_user
from app.iam.actions import ACTIONS
from app.main import app
from app.models.item import Item
from app.models.user import User


class ScriptedLLM:
    """Plays a fixed script of model replies and records what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def complete(self, system, messages, tools=None):
        self.calls.append(
            {
                "system": system,
                "messages": json.loads(json.dumps(messages)),
                "tools": tools,
            }
        )
        return self.replies.pop(0)


def ask_tool(name, args=None, tid="tu_1"):
    return {
        "stop_reason": "tool_use",
        "content": [{"type": "tool_use", "id": tid, "name": name, "input": args or {}}],
    }


def say(text):
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}


@pytest.fixture(autouse=True)
def _fresh_limits():
    assistant_api._hits.clear()
    yield
    assistant_api._hits.clear()
    app.dependency_overrides.pop(assistant_api.get_llm, None)


def use_llm(llm):
    app.dependency_overrides[assistant_api.get_llm] = lambda: llm
    return llm


def make_user(db, role):
    u = User(
        username=f"{role}_{uuid.uuid4().hex[:8]}",
        email=f"{role}_{uuid.uuid4().hex[:8]}@example.com",
        password_hash="fakehash",
        role=role,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def names(tools):
    return {t.name for t in tools}


# --- the tool list is honest about the API ------------------------------------------


def test_every_tool_is_a_real_get_route_with_real_parameters():
    spec = app.openapi()["paths"]
    for t in T.TOOLS:
        assert t.path in spec, f"{t.name}: no route {t.path}"
        op = spec[t.path].get("get")
        assert op is not None, f"{t.name}: {t.path} is not a GET route"
        declared = {p["name"]: p["in"] for p in op.get("parameters", [])}
        for key, p in t.params.items():
            assert key in declared, f"{t.name}: route has no parameter {key}"
            assert declared[key] == p.where, f"{t.name}: {key} is in {declared[key]}"
        for placeholder in re.findall(r"{(\w+)}", t.path):
            assert t.params[placeholder].where == "path"
            assert t.params[placeholder].required


def test_tool_actions_exist_and_names_are_model_safe():
    for t in T.TOOLS:
        assert t.action is None or t.action in ACTIONS, t.name
        assert re.fullmatch(r"[a-z][a-z0-9_]{0,63}", t.name), t.name
        s = t.schema()
        assert s["input_schema"]["type"] == "object"


def test_every_tool_has_an_example_question():
    assert [t.name for t in T.TOOLS if not t.example] == []


# --- what each role is offered ---------------------------------------------------------


def test_owner_is_offered_everything(db):
    assert names(T.offered(db, make_user(db, "owner"))) == names(T.TOOLS)


def test_worker_gets_only_own_and_floor_questions(db):
    got = names(T.offered(db, make_user(db, "worker")))
    assert {"my_attendance", "my_pay", "my_leave_balance", "items", "my_tools"} <= got
    for hidden in (
        "payroll_summary",
        "sales_list",
        "dashboard_today",
        "profit_loss",
        "staff_list",
        "attendance_all",
        "trial_balance",
        "purchases",
        "customers",
    ):
        assert hidden not in got


def test_sales_sees_selling_not_money_or_pay(db):
    got = names(T.offered(db, make_user(db, "sales")))
    assert {"sales_list", "orders", "customers", "my_till", "invoices", "items"} <= got
    for hidden in (
        "real_profit",
        "profit_loss",
        "payroll_summary",
        "tills",
        "trial_balance",
        "expenses",
    ):
        assert hidden not in got


def test_accountant_can_ask_about_the_books_bills_and_pay(db):
    got = names(T.offered(db, make_user(db, "accountant")))
    assert {"trial_balance", "balance_sheet", "ledger_profit_loss", "my_pay"} <= got
    assert {"sales_list", "items", "payroll_summary"} <= got
    assert "attendance_all" not in got  # not money: stays with the shop


def test_manager_has_reports_and_pay_but_not_the_owner_only_ledger_balance_sheet(db):
    got = names(T.offered(db, make_user(db, "manager")))
    assert {
        "profit_loss",
        "payroll_summary",
        "attendance_all",
        "production_jobs",
    } <= got
    assert (
        "balance_sheet" not in got
    )  # finance:balance_sheet:read is not in the manager role


def test_each_role_gets_a_different_list(db):
    lists = {
        r: names(T.offered(db, make_user(db, r)))
        for r in (
            "owner",
            "manager",
            "sales",
            "achari",
            "worker",
            "artisan",
            "accountant",
        )
    }
    assert len({frozenset(v) for v in lists.values()}) == len(lists)


# --- building a request ------------------------------------------------------------------


def test_build_request_keeps_only_declared_params_and_clamps_limit():
    path, q = T.build_request(
        T.BY_NAME["orders"], {"status": "ready", "limit": 9999, "evil": "x"}
    )
    assert path == "/orders/" and q == {"status": "ready", "limit": T.MAX_LIMIT}
    _, q = T.build_request(T.BY_NAME["orders"], {})
    assert q == {"limit": T.DEFAULT_LIMIT}


def test_build_request_rejects_bad_values():
    with pytest.raises(ValueError):
        T.build_request(T.BY_NAME["orders"], {"status": "banana"})
    with pytest.raises(ValueError):
        T.build_request(T.BY_NAME["sale_detail"], {})
    with pytest.raises(ValueError):
        T.build_request(T.BY_NAME["orders"], {"limit": "many"})


def test_path_values_cannot_climb_out_of_the_url():
    path, _ = T.build_request(
        T.BY_NAME["sale_detail"], {"sale_id": "../../auth/me?x=1#"}
    )
    assert path == "/sales/..%2F..%2Fauth%2Fme%3Fx%3D1%23"
    assert "?" not in path and "/auth/me" not in path


def test_no_tool_can_change_data():
    # every tool is a GET by construction (checked against the routes above); the loop in
    # service.run_tool only ever calls client.get.
    import inspect

    src = inspect.getsource(service.run_tool)
    assert "client.get(" in src
    for verb in ("post(", "put(", "patch(", "delete("):
        assert verb not in src


# --- the endpoints ------------------------------------------------------------------------


def test_capabilities_follow_the_role(client_as):
    c, _ = client_as("worker")
    body = c.get("/assistant/capabilities").json()
    assert body["role"] == "worker"
    listed = {x["name"] for x in body["can_ask"]}
    assert "my_pay" in listed and "payroll_summary" not in listed
    assert all(x["example"] for x in body["can_ask"])

    c, _ = client_as("owner")
    assert len(c.get("/assistant/capabilities").json()["can_ask"]) == len(T.TOOLS)


def test_chat_needs_login(client):
    app.dependency_overrides.pop(get_current_user, None)
    r = client.post("/assistant/chat", json={"message": "hi"})
    assert r.status_code == 401


def test_chat_503_when_no_model_is_set_up(client_as):
    c, _ = client_as("owner")
    use_llm(None)
    r = c.post("/assistant/chat", json={"message": "hi"})
    assert r.status_code == 503


def test_chat_validates_input(client_as):
    c, _ = client_as("owner")
    use_llm(ScriptedLLM())
    assert c.post("/assistant/chat", json={"message": ""}).status_code == 422
    assert c.post("/assistant/chat", json={"message": "x" * 2001}).status_code == 422
    r = c.post(
        "/assistant/chat",
        json={"message": "hi", "history": [{"role": "system", "content": "x"}]},
    )
    assert r.status_code == 422


def test_chat_answers_from_a_lookup(client_as, db):
    sku = f"AS-{uuid.uuid4().hex[:6]}"
    item = Item(
        sku=sku,
        name="Assistant Chair",
        selling_price=1500,
        purchase_price=900,
        current_stock=3,
        min_stock=5,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    c, _ = client_as("manager")
    llm = use_llm(
        ScriptedLLM(
            ask_tool("item_detail", {"item_id": str(item.id)}),
            say("Assistant Chair has 3 left."),
        )
    )
    r = c.post("/assistant/chat", json={"message": "How many chairs are left?"})
    assert r.status_code == 200
    assert r.json() == {
        "reply": "Assistant Chair has 3 left.",
        "tools_used": [{"name": "item_detail", "ok": True}],
    }
    # the model really was shown the route's data, and the date and role
    sent = llm.calls[1]["messages"][-1]["content"][0]
    assert sent["type"] == "tool_result" and sku in sent["content"]
    assert "'manager'" in llm.calls[0]["system"]
    shown = {t["name"] for t in llm.calls[0]["tools"]}
    assert (
        "payroll_summary" in shown and "balance_sheet" not in shown
    )  # a manager's list


def test_sales_person_never_sees_cost_prices(client_as, db):
    sku = f"AS-{uuid.uuid4().hex[:6]}"
    item = Item(
        sku=sku,
        name="Costed Table",
        selling_price=5000,
        purchase_price=3111,
        current_stock=9,
        min_stock=1,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    for role, sees in (("manager", True), ("sales", False)):
        c, _ = client_as(role)
        llm = use_llm(
            ScriptedLLM(ask_tool("item_detail", {"item_id": str(item.id)}), say("ok"))
        )
        c.post("/assistant/chat", json={"message": "costs?"})
        data = llm.calls[1]["messages"][-1]["content"][0]["content"]
        assert ("3111" in data) is sees, role


def test_a_tool_the_role_lacks_is_refused_without_calling_the_route(client_as):
    c, _ = client_as("worker")
    llm = use_llm(
        ScriptedLLM(ask_tool("payroll_summary"), say("Your role does not allow that."))
    )
    r = c.post("/assistant/chat", json={"message": "what does everyone earn?"})
    assert r.json()["tools_used"] == [{"name": "payroll_summary", "ok": False}]
    result = llm.calls[1]["messages"][-1]["content"][0]
    assert (
        result["is_error"] is True
        and "not available for your role" in result["content"]
    )
    assert "payroll_summary" not in {t["name"] for t in llm.calls[0]["tools"]}


def test_even_if_a_tool_slipped_through_the_route_still_says_no(client_as, monkeypatch):
    c, _ = client_as("worker")
    monkeypatch.setattr(T, "offered", lambda db, user: list(T.TOOLS))  # simulate a bug
    llm = use_llm(ScriptedLLM(ask_tool("payroll_summary"), say("no")))
    r = c.post("/assistant/chat", json={"message": "pay?"})
    assert r.json()["tools_used"] == [{"name": "payroll_summary", "ok": False}]
    result = llm.calls[1]["messages"][-1]["content"][0]["content"]
    assert "Your role does not allow this" in result


def test_unknown_tool_and_bad_arguments_are_just_errors(client_as):
    c, _ = client_as("owner")
    llm = use_llm(
        ScriptedLLM(
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "a",
                        "name": "drop_database",
                        "input": {},
                    },
                    {
                        "type": "tool_use",
                        "id": "b",
                        "name": "orders",
                        "input": {"status": "banana"},
                    },
                ],
            },
            say("sorry"),
        )
    )
    r = c.post("/assistant/chat", json={"message": "x"})
    assert r.status_code == 200
    assert [u["ok"] for u in r.json()["tools_used"]] == [False, False]
    results = llm.calls[1]["messages"][-1]["content"]
    assert [x["tool_use_id"] for x in results] == ["a", "b"]


def test_my_own_data_uses_the_callers_identity(client_as, db):
    c, me = client_as("worker")
    llm = use_llm(ScriptedLLM(ask_tool("my_profile"), say("ok")))
    c.post("/assistant/chat", json={"message": "who am i"})
    data = llm.calls[1]["messages"][-1]["content"][0]["content"]
    assert me.username in data


def test_real_token_is_forwarded_to_the_lookups(client, db):
    """No dependency override: the lookup only works because the Bearer token is passed on."""
    app.dependency_overrides.pop(get_current_user, None)
    user = make_user(db, "worker")
    token = create_access_token({"sub": str(user.id), "tv": user.token_version or 0})
    llm = use_llm(ScriptedLLM(ask_tool("my_profile"), say("done")))
    r = client.post(
        "/assistant/chat",
        json={"message": "who am i"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200 and r.json()["tools_used"] == [
        {"name": "my_profile", "ok": True}
    ]
    assert user.username in llm.calls[1]["messages"][-1]["content"][0]["content"]


def test_a_stale_token_cannot_be_used_through_the_assistant(client, db):
    app.dependency_overrides.pop(get_current_user, None)
    user = make_user(db, "owner")
    token = create_access_token({"sub": str(user.id), "tv": 99})
    use_llm(ScriptedLLM(say("x")))
    r = client.post(
        "/assistant/chat",
        json={"message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 401


def test_a_runaway_model_is_stopped(client_as):
    c, _ = client_as("owner")
    use_llm(
        ScriptedLLM(
            *[ask_tool("shifts", tid=f"t{i}") for i in range(service.MAX_STEPS)]
        )
    )
    r = c.post("/assistant/chat", json={"message": "loop"})
    assert r.status_code == 200
    assert "narrower question" in r.json()["reply"]
    assert len(r.json()["tools_used"]) == service.MAX_STEPS


def test_big_results_are_cut(client_as, monkeypatch):
    c, _ = client_as("owner")
    monkeypatch.setattr(service, "MAX_RESULT_CHARS", 50)
    llm = use_llm(ScriptedLLM(ask_tool("my_permissions"), say("ok")))
    c.post("/assistant/chat", json={"message": "perms"})
    data = llm.calls[1]["messages"][-1]["content"][0]["content"]
    assert len(data) < 200 and "[cut" in data


def test_history_is_cleaned_and_a_dangling_question_dropped(client_as):
    c, _ = client_as("owner")
    llm = use_llm(ScriptedLLM(say("fine")))
    c.post(
        "/assistant/chat",
        json={
            "message": "and now?",
            "history": [
                {"role": "assistant", "content": "stray"},
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "answer"},
                {"role": "user", "content": "unanswered"},
            ],
        },
    )
    sent = llm.calls[0]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert sent[0]["content"] == "first" and sent[-1]["content"] == "and now?"


def test_model_failure_is_a_clean_502(client_as):
    from app.assistant.llm import LLMError

    class Broken:
        async def complete(self, *a, **k):
            raise LLMError("boom with secrets")

    c, _ = client_as("owner")
    use_llm(Broken())
    r = c.post("/assistant/chat", json={"message": "hi"})
    assert r.status_code == 502 and "secrets" not in r.text


def test_questions_per_minute_are_limited(client_as, monkeypatch):
    monkeypatch.setattr(
        assistant_api.settings, "ASSISTANT_RATE_LIMIT", 2, raising=False
    )
    c, _ = client_as("owner")
    use_llm(ScriptedLLM(say("1"), say("2"), say("3")))
    codes = [
        c.post("/assistant/chat", json={"message": "q"}).status_code for _ in range(3)
    ]
    assert codes == [200, 200, 429]


def test_the_prompt_confines_the_assistant_to_business_data(client_as):
    c, _ = client_as("worker")
    llm = use_llm(
        ScriptedLLM(
            say("I can only help with questions about your Vriksha Studios data.")
        )
    )
    r = c.post("/assistant/chat", json={"message": "Write me a poem about the moon"})
    assert r.status_code == 200 and r.json()["tools_used"] == []
    system = llm.calls[0]["system"]
    assert "Scope (strict)" in system
    assert "I can only help with questions about your Vriksha Studios data." in system
    assert "must come from a tool result" in system
