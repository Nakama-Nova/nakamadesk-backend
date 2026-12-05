"""What the assistant may look up: a fixed list of read-only questions.

Every tool is ONE existing GET route of this API. The assistant calls it with the asking
person's own login token, so the route does the real permission work: role rights, place
limits, hidden cost prices, "only your own" lists. This file only decides which tools to
OFFER the model (so it never wastes a turn on something the role cannot do) and how to
describe them. A tool the person lacks is refused twice: not offered, and the route says 403.

Adding a question = adding one Tool here that points at a GET route. Never point a Tool at
a route that changes data: tests/test_assistant.py fails if one does.
"""

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.iam import evaluator
from app.iam import service as iam
from app.models.user import User

# parameter kinds. "path" parameters are put into the URL, the rest go in the query string.
STR, INT = "string", "integer"


@dataclass(frozen=True)
class Param:
    kind: str
    help: str
    where: str = "query"  # "query" | "path"
    required: bool = False
    options: tuple = ()


@dataclass(frozen=True)
class Tool:
    name: str
    help: str  # what it answers, written for the model
    path: str  # the GET route; {name} marks a path parameter
    action: Optional[str] = (
        None  # the IAM action the route needs; None = any staff member
    )
    params: Dict[str, Param] = field(default_factory=dict)
    example: str = ""  # a question a person might type, shown in the app's help

    def schema(self) -> dict:
        """The tool as the model sees it (Anthropic tool format)."""
        props, required = {}, []
        for key, p in self.params.items():
            prop = {"type": p.kind, "description": p.help}
            if p.options:
                prop["enum"] = list(p.options)
            props[key] = prop
            if p.required:
                required.append(key)
        return {
            "name": self.name,
            "description": self.help,
            "input_schema": {
                "type": "object",
                "properties": props,
                "required": required,
            },
        }


# --- shared parameters --------------------------------------------------------------
LIMIT = Param(INT, "How many rows to return (default 10, at most 25).")
FROM = Param(STR, "First day, as YYYY-MM-DD.")
TO = Param(STR, "Last day, as YYYY-MM-DD.")
ON = Param(STR, "A day, as YYYY-MM-DD.")


def _id(what: str) -> Param:
    return Param(
        STR, f"The id (UUID) of the {what}, taken from an earlier result.", "path", True
    )


def _t(name, help, path, action=None, example="", **params) -> Tool:
    return Tool(name, help, path, action, params, example)


TOOLS: List[Tool] = [
    # ---- about me (every signed-in person) ------------------------------------------
    _t(
        "my_profile",
        "Who I am: name, role, wage type, manager.",
        "/auth/me",
        example="Who am I signed in as?",
    ),
    _t(
        "my_permissions",
        "Everything my role allows me to do in the app.",
        "/iam/me",
        example="What can I do in this app?",
    ),
    _t(
        "my_attendance_today",
        "My check-in and check-out for today.",
        "/attendance/me/today",
        example="Have I checked in today?",
    ),
    _t(
        "my_attendance",
        "My own attendance records for a period.",
        "/attendance/my",
        example="How many days was I present this month?",
        start_date=FROM,
        end_date=TO,
        limit=LIMIT,
    ),
    _t(
        "my_pay",
        "What I am owed, my advance balance and my latest pay-outs.",
        "/payroll/me",
        example="How much wage am I owed?",
    ),
    _t(
        "my_pending_wages",
        "My unpaid daily-wage days.",
        "/wages/pending",
        example="Which of my days are not paid yet?",
    ),
    _t(
        "my_leave_balance",
        "My leave balance per leave type.",
        "/leave/balances/me",
        example="How many leave days do I have left?",
        on=ON,
    ),
    _t(
        "leave_types",
        "The kinds of leave the business offers.",
        "/leave/types",
        example="What kinds of leave are there?",
    ),
    _t(
        "my_team",
        "My manager and the people who report to me.",
        "/team/me",
        example="Who is my manager?",
    ),
    _t(
        "my_tools",
        "Workshop tools currently issued to me.",
        "/tools/mine",
        example="Which tools do I have with me?",
    ),
    _t(
        "notifications",
        "The latest notifications in my feed.",
        "/notifications",
        example="Any new notifications?",
        limit=LIMIT,
    ),
    _t(
        "holidays",
        "Public holidays and the shift list.",
        "/holidays",
        example="Which days are holidays this year?",
        year=Param(INT, "Year, e.g. 2026."),
    ),
    _t(
        "shifts",
        "Work shifts and their timings.",
        "/shifts",
        example="What are the shift timings?",
    ),
    # ---- the dashboard and reports ----------------------------------------------------
    _t(
        "dashboard_today",
        "Today's sales count and revenue, low-stock count, pending wages total and top products.",
        "/dashboard/summary",
        "reports:dashboard:read",
        "How are sales today?",
    ),
    _t(
        "sales_report",
        "Sales totals, revenue, order counts and breakdown for a date range.",
        "/reports/sales",
        "reports:report:read",
        "What was last month's revenue?",
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "top_products",
        "Best-selling products by units and revenue.",
        "/reports/top-products",
        "reports:report:read",
        "What are our best sellers?",
        start_date=FROM,
        end_date=TO,
        limit=LIMIT,
    ),
    _t(
        "compare_periods",
        "Revenue, bill count, average bill and discount of a period (this month so far if no dates) against the same number of days just before, with the percentage change.",
        "/reports/compare",
        "reports:report:read",
        "Are we doing better than last month?",
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "product_earnings",
        "Per product: units sold, money before tax, cost (at today's cost price), what was earned and the margin, biggest earner first.",
        "/reports/product-earnings",
        "reports:report:read",
        "Which products make the most profit?",
        start_date=FROM,
        end_date=TO,
        limit=LIMIT,
    ),
    _t(
        "customer_value",
        "The customers who spent most (in the period, or ever), past buyers who have gone quiet, and the walk-in total.",
        "/reports/customers",
        "reports:report:read",
        "Which good customers have stopped coming?",
        start_date=FROM,
        end_date=TO,
        quiet_days=Param(
            INT, "Days without a bill before a customer counts as quiet (default 90)."
        ),
        limit=LIMIT,
    ),
    _t(
        "stock_cover",
        "How many days the free stock of each selling product will last at its recent rate of sale, soonest to run out first.",
        "/reports/stock-cover",
        "reports:report:read",
        "What will run out soon?",
        window_days=Param(
            INT, "Days of past sales to rate by (default 90, at least 7)."
        ),
        limit=LIMIT,
    ),
    _t(
        "inventory_report",
        "Stock value and low-stock overview of the whole inventory.",
        "/reports/inventory",
        "reports:report:read",
        "What is our stock worth?",
    ),
    _t(
        "profit_loss",
        "Profit and loss analytics for a date range.",
        "/reports/profit-loss",
        "reports:report:read",
        "What was the profit this quarter?",
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "real_profit",
        "Real profit report (sales minus actual costs) for a date range.",
        "/reports/profit",
        "reports:report:read",
        "What did we really make this year?",
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "gst_summary",
        "GST summary for a date range. The shop is not GST-registered yet, so this is normally zero.",
        "/reports/gst-summary",
        "reports:report:read",
        "What is the GST summary?",
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "budgets",
        "Current budgets and how much of each is used.",
        "/budgets/current",
        "budgets:budget:read",
        "Are we within budget?",
    ),
    _t(
        "budget_warnings",
        "Budgets that are close to or over their limit.",
        "/budgets/warnings",
        "budgets:budget:read",
        "Which budgets are overspent?",
    ),
    _t(
        "expenses",
        "Expenses in a period, optionally by category.",
        "/expenses/",
        "expenses:expense:write",
        "What did we spend on transport this month?",
        start_date=FROM,
        end_date=TO,
        category=Param(STR, "Expense category."),
    ),
    _t(
        "expense_summary",
        "Expense totals per category for a period.",
        "/expenses/summary",
        "expenses:expense:write",
        "What is our total spend this month?",
        start_date=FROM,
        end_date=TO,
    ),
    # ---- selling ----------------------------------------------------------------------
    _t(
        "sales_list",
        "Recent bills (sales), newest first. Use `date` for one day.",
        "/sales/",
        "sales:sale:read",
        "Show today's bills",
        date=Param(STR, "One day, YYYY-MM-DD."),
        customer_id=Param(STR, "Only this customer's id."),
        limit=LIMIT,
    ),
    _t(
        "sale_detail",
        "One bill with its totals and payments.",
        "/sales/{sale_id}",
        "sales:sale:read",
        "Open that bill",
        sale_id=_id("sale"),
    ),
    _t(
        "sale_items",
        "The line items of one bill.",
        "/sales/{sale_id}/items",
        "sales:sale:read",
        "What was on that bill?",
        sale_id=_id("sale"),
    ),
    _t(
        "sale_returns",
        "Returns and credit notes made against one bill.",
        "/sales/{sale_id}/returns",
        "sales:sale:read",
        "Was anything returned on that bill?",
        sale_id=_id("sale"),
    ),
    _t(
        "invoices",
        "Issued invoices, newest first.",
        "/invoices/",
        "sales:invoice:read",
        "Show recent invoices",
        limit=LIMIT,
    ),
    _t(
        "invoice_detail",
        "One invoice by its number.",
        "/invoices/{invoice_number}",
        "sales:invoice:read",
        "Open invoice INV-2026-0001",
        invoice_number=Param(STR, "The invoice number.", "path", True),
    ),
    _t(
        "orders",
        "Orders, newest first. Filter by status or search by number, customer name or phone.",
        "/orders/",
        "sales:order:read",
        "Which orders are ready for delivery?",
        status=Param(
            STR,
            "Order status.",
            options=(
                "draft",
                "confirmed",
                "in_production",
                "ready",
                "delivered",
                "cancelled",
            ),
        ),
        order_type=Param(STR, "standard or custom.", options=("standard", "custom")),
        source=Param(
            STR,
            "pos (made in the shop) or web (website checkout).",
            options=("pos", "web"),
        ),
        search=Param(STR, "Order number, customer name or phone contains this."),
        customer_id=Param(STR, "Only this customer's id."),
        limit=LIMIT,
    ),
    _t(
        "order_detail",
        "One order with items, payments and status.",
        "/orders/{order_id}",
        "sales:order:read",
        "Open that order",
        order_id=_id("order"),
    ),
    _t(
        "customer_search",
        "Find a customer by phone number.",
        "/customers/search",
        "sales:customer:read",
        "Find the customer with phone 98450",
        phone=Param(STR, "Phone number or part of it.", required=True),
    ),
    _t(
        "customers",
        "The customer list.",
        "/customers/",
        "sales:customer:read",
        "List our customers",
        limit=LIMIT,
    ),
    _t(
        "customer_detail",
        "One customer.",
        "/customers/{customer_id}",
        "sales:customer:read",
        "Open that customer",
        customer_id=_id("customer"),
    ),
    _t(
        "my_till",
        "My open cash till for the shift, if any.",
        "/pos/sessions/current",
        "pos:till:open",
        "Is my till open?",
    ),
    _t(
        "tills",
        "Every till session and its Z-report totals.",
        "/pos/sessions",
        "pos:till:manage",
        "Show yesterday's till sessions",
        day=Param(STR, "A day, YYYY-MM-DD."),
        limit=LIMIT,
    ),
    # ---- stock and buying -------------------------------------------------------------
    _t(
        "items",
        "Products and their stock. Cost prices appear only if my role may see them.",
        "/items/",
        "items:item:read",
        "Which items are low on stock?",
        item_type=Param(
            STR, "furniture or sculpture.", options=("furniture", "sculpture")
        ),
        limit=LIMIT,
    ),
    _t(
        "item_detail",
        "One product: price, stock and (if allowed) cost.",
        "/items/{item_id}",
        "items:item:read",
        "Tell me about that item",
        item_id=_id("item"),
    ),
    _t(
        "held_stock",
        "Units set aside for confirmed orders, per item.",
        "/items/held",
        "items:item:read",
        "What stock is reserved for orders?",
    ),
    _t(
        "stock_levels",
        "Stock per location (shop, workshop, yards).",
        "/stock/levels",
        "inventory:stock_location:view",
        "How much stock is in the shop?",
        location_id=Param(STR, "Only this location's id."),
        item_id=Param(STR, "Only this item."),
        limit=LIMIT,
    ),
    _t(
        "stock_transfers",
        "Recent stock moves between locations.",
        "/stock/transfers",
        "inventory:stock_location:view",
        "What was moved to the shop recently?",
        limit=LIMIT,
    ),
    _t(
        "raw_materials",
        "Raw materials and how much is in stock.",
        "/raw-materials/",
        "inventory:raw_material:read",
        "How much teak do we have?",
        limit=LIMIT,
    ),
    _t(
        "raw_material_detail",
        "One raw material.",
        "/raw-materials/{id}",
        "inventory:raw_material:read",
        "Open that material",
        id=_id("raw material"),
    ),
    _t(
        "stock_movements",
        "The ledger of stock coming in and going out.",
        "/inventory/movements",
        "inventory:master:read",
        "What happened to that item's stock?",
        item_id=Param(STR, "Only this item's id."),
        raw_material_id=Param(STR, "Only this raw material's id."),
        limit=LIMIT,
    ),
    _t(
        "suppliers",
        "Suppliers.",
        "/suppliers/",
        "inventory:master:read",
        "Who are our suppliers?",
    ),
    _t(
        "purchases",
        "Purchases from suppliers, newest first.",
        "/purchases/",
        "purchases:purchase:read",
        "What did we buy this week?",
        limit=LIMIT,
    ),
    _t(
        "purchase_detail",
        "One purchase with its lines.",
        "/purchases/{purchase_id}",
        "purchases:purchase:read",
        "Open that purchase",
        purchase_id=_id("purchase"),
    ),
    _t(
        "timber_summary",
        "Timber yard stock grouped by species and grade.",
        "/timber/summary",
        "timber:lot:read",
        "How much timber is in the yard?",
    ),
    _t(
        "timber_lots",
        "Timber lots and where they are.",
        "/timber/lots",
        "timber:lot:read",
        "Which teak lots are seasoned?",
        q=Param(STR, "Search text."),
        status=Param(STR, "Lot status."),
        seasoning=Param(STR, "Seasoning stage."),
        limit=LIMIT,
    ),
    # ---- making -----------------------------------------------------------------------
    _t(
        "production_jobs",
        "Production jobs and who works on them.",
        "/production/jobs",
        "production:job:read",
        "Which jobs are in progress?",
        status=Param(
            STR,
            "Job status.",
            options=("pending", "in_progress", "completed", "cancelled"),
        ),
        order_id=Param(STR, "Only jobs of this order."),
        limit=LIMIT,
    ),
    _t(
        "production_job_detail",
        "One production job.",
        "/production/jobs/{job_id}",
        "production:job:read",
        "Open that job",
        job_id=_id("job"),
    ),
    _t(
        "bom",
        "The bill of materials of an item (what it is made of) and its material cost.",
        "/bom/item/{item_id}",
        "bom:entry:read",
        "What goes into that chair?",
        item_id=_id("item"),
    ),
    _t(
        "machines",
        "Machines and their status.",
        "/machines/",
        "machines:machine:read",
        "Which machines are down?",
        status=Param(STR, "Machine status."),
        limit=LIMIT,
    ),
    _t(
        "machines_due",
        "Machines due for servicing soon.",
        "/machines/due",
        "machines:machine:read",
        "What needs servicing this week?",
        within_days=Param(INT, "Look this many days ahead."),
    ),
    _t(
        "tools",
        "Workshop tools and who holds them.",
        "/tools/",
        "machines:tool:view",
        "Where is the router?",
        status=Param(STR, "Tool status."),
        limit=LIMIT,
    ),
    _t(
        "lab_restorations",
        "Temple restoration projects.",
        "/restorations",
        "restoration:project:access",
        "What restorations are open?",
        status=Param(STR, "Project status."),
    ),
    _t(
        "restoration_cost",
        "What one restoration has cost so far.",
        "/restorations/{restoration_id}/cost",
        "restoration:cost:read",
        "What has that restoration cost?",
        restoration_id=_id("restoration"),
    ),
    _t(
        "scans",
        "Scan jobs and their progress.",
        "/scans",
        None,
        "Is my scan finished?",
        status=Param(STR, "Scan status."),
        limit=LIMIT,
    ),
    # ---- people -----------------------------------------------------------------------
    _t(
        "staff_list",
        "The staff list. Pay appears only if my role may see it.",
        "/auth/",
        "people:user:read",
        "Who works here?",
    ),
    _t(
        "attendance_all",
        "Everyone's attendance for a period.",
        "/attendance/all",
        "attendance:record:read_all",
        "Who was absent yesterday?",
        user_id=Param(STR, "Only this person's id."),
        start_date=FROM,
        end_date=TO,
        location_status=Param(
            STR, "on_site or off_site.", options=("on_site", "off_site")
        ),
        limit=LIMIT,
    ),
    _t(
        "team_attendance",
        "Attendance of the people in my reporting line for a day.",
        "/team/attendance",
        None,
        "Is my team in today?",
        on=ON,
    ),
    _t(
        "team_tree",
        "The reporting tree (who reports to whom).",
        "/team/tree",
        None,
        "Show the reporting lines",
    ),
    _t(
        "payroll_summary",
        "What every person is owed and owes back.",
        "/payroll/summary",
        "payroll:summary:read",
        "What do we owe in wages?",
    ),
    _t(
        "payroll_payments",
        "Wage pay-outs made (mine, or anyone's if my role allows).",
        "/payroll/payments",
        None,
        "What was paid last week?",
        user_id=Param(STR, "Only this person's id."),
        start_date=FROM,
        end_date=TO,
    ),
    _t(
        "advances",
        "A person's advance ledger (mine, or anyone's if my role allows).",
        "/payroll/advances/{user_id}",
        None,
        "How much advance does Ravi owe?",
        user_id=_id("person"),
    ),
    _t(
        "leave_requests",
        "Leave requests (mine, or everyone's if my role allows).",
        "/leave/requests",
        None,
        "Which leave requests are waiting?",
        status=Param(STR, "pending, approved, rejected or cancelled."),
        user_id=Param(STR, "Only this person's id."),
        **{"from": Param(STR, "From day, YYYY-MM-DD.")},  # `from` is a Python keyword
        to=Param(STR, "To day, YYYY-MM-DD."),
    ),
    _t(
        "leave_balances",
        "Leave balances of people.",
        "/leave/balances",
        "leave:balance:read_all",
        "Who has leave left?",
        user_id=Param(STR, "Only this person's id."),
        on=ON,
    ),
    _t(
        "wage_history",
        "A person's pay-rate history.",
        "/people/users/{user_id}/wages",
        "people:wage:history_read",
        "How has Ravi's wage changed?",
        user_id=_id("person"),
    ),
    # ---- money (ledger) ---------------------------------------------------------------
    _t(
        "trial_balance",
        "Trial balance from the finance ledger.",
        "/finance/trial-balance",
        "finance:ledger:read",
        "Show the trial balance",
        as_of=Param(STR, "As of day, YYYY-MM-DD."),
    ),
    _t(
        "ledger_profit_loss",
        "Profit and loss from the finance ledger.",
        "/finance/profit-and-loss",
        "finance:ledger:read",
        "Profit and loss for this quarter",
        **{"from": Param(STR, "From day, YYYY-MM-DD.")},
        to=Param(STR, "To day, YYYY-MM-DD."),
    ),
    _t(
        "balance_sheet",
        "Balance sheet from the finance ledger.",
        "/finance/balance-sheet",
        "finance:balance_sheet:read",
        "Show the balance sheet",
        as_of=Param(STR, "As of day, YYYY-MM-DD."),
    ),
    _t(
        "journal_entries",
        "Journal entries of the finance ledger.",
        "/finance/entries",
        "finance:ledger:read",
        "Show recent journal entries",
        **{"from": Param(STR, "From day, YYYY-MM-DD.")},
        to=Param(STR, "To day, YYYY-MM-DD."),
        limit=LIMIT,
    ),
    # ---- documents and website --------------------------------------------------------
    _t(
        "letters",
        "Issued quotations, confirmations, receipts and other letters I may see.",
        "/letters",
        None,
        "Show recent quotations",
        kind=Param(STR, "Letter kind, e.g. quotation."),
        search=Param(STR, "Number, name or subject contains this."),
        limit=LIMIT,
    ),
    _t(
        "comments_to_review",
        "Customer comments waiting for review.",
        "/comments",
        "comments:comment:review",
        "Any comments to approve?",
        status=Param(STR, "pending, approved or rejected."),
    ),
    _t(
        "site_stats",
        "Website visitor counts.",
        "/site/stats",
        "site:stats:read",
        "How many visitors did the website get?",
        days=Param(INT, "How many past days."),
    ),
]

BY_NAME: Dict[str, Tool] = {t.name: t for t in TOOLS}
assert len(BY_NAME) == len(TOOLS), "duplicate tool name"

DEFAULT_LIMIT, MAX_LIMIT = 10, 25


def offered(db: Session, user: User) -> List[Tool]:
    """The tools this person's role can use, from their own IAM statements."""
    stmts = iam.statements_for(db, user)
    ctx = {"user_id": user.id}
    scopes = {sc for _, sc in stmts if sc}

    def may(action: str) -> bool:
        if evaluator.decide(stmts, action, "*", ctx):
            return True
        # a place-limited role (e.g. manager of one workshop) holds it for some places
        return any(
            evaluator.decide(stmts, action, "*", {**ctx, "plant_unit_id": sc})
            for sc in scopes
        )

    return [t for t in TOOLS if t.action is None or may(t.action)]


def build_request(tool: Tool, args: dict) -> tuple:
    """(path, query) for the route, or raise ValueError saying what is wrong.

    Only the declared parameters are used; anything else the model sends is dropped.
    Path values are percent-encoded so they cannot climb out of their place in the URL.
    """
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    path, query = tool.path, {}
    for key, p in tool.params.items():
        value = args.get(key)
        if value is None or value == "":
            if p.required:
                raise ValueError(f"{key} is required")
            continue
        if p.kind == INT:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a whole number") from None
        else:
            value = str(value)[:200]
        if p.options and value not in p.options:
            raise ValueError(f"{key} must be one of: {', '.join(p.options)}")
        if p.where == "path":
            path = path.replace("{" + key + "}", quote(str(value), safe=""))
        else:
            query[key] = value
    if "limit" in tool.params:
        query["limit"] = min(max(int(query.get("limit", DEFAULT_LIMIT)), 1), MAX_LIMIT)
    return path, query


def describe(tools: Iterable[Tool]) -> List[dict]:
    return [
        {"name": t.name, "description": t.help, "example": t.example} for t in tools
    ]
