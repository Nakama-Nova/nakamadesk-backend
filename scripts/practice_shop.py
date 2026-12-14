"""A practice shop for learning: one sign-in for each role and one example of every money job.

Everything goes into its own database, vriksha_practice, on THIS computer's Postgres. The real
shop is never touched: the script refuses any database server that is not localhost.

    python scripts/practice_shop.py            make it (first time), then run it and open the desk app
    python scripts/practice_shop.py --reset    throw the practice data away and start fresh
    python scripts/practice_shop.py --seed     only make the data, then stop

The money is made through the real API, signed in as the role that would do the job, so the
numbers are the program's own. docs/practice/money-for-beginners.html explains each of them.
"""

import calendar
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
DB_NAME = "vriksha_practice"
PORT = 8765
PASSWORD = "Practice@12345"  # practice data on this computer only
ROLES = ("owner", "manager", "accountant", "sales", "achari", "worker", "artisan")
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "VrikshaPractice"


def practice_url():
    load_dotenv(find_dotenv())
    url = make_url(os.getenv("DATABASE_URL", ""))
    if url.host not in ("localhost", "127.0.0.1", "::1"):
        sys.exit("Stopped: DATABASE_URL is not on this computer. Nothing was changed.")
    return url.set(database=DB_NAME)


def prepare_database(url, reset: bool) -> bool:
    """Create the practice database; True when it still needs its example data."""
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if reset:
            c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)"))
        exists = c.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": DB_NAME}
        ).scalar()
        if not exists:
            c.execute(text(f"CREATE DATABASE {DB_NAME}"))
    admin.dispose()
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    practice = create_engine(url)
    with practice.connect() as c:
        users = c.execute(text("SELECT count(*) FROM users")).scalar()
    practice.dispose()
    if 0 < users < len(ROLES):
        sys.exit("The practice data is only half made. Run again with --reset.")
    return users == 0


def seed() -> dict:
    """Run one example of each money job. Returns the figures the guide quotes."""
    from fastapi.testclient import TestClient

    from app.db.session import SessionLocal
    from app.main import app
    from app.services import auth_service
    from app.services.loan_interest import add_months

    api = TestClient(app)
    tokens: dict = {}
    ids: dict = {}

    def call(role, method, path, body=None):
        r = api.request(
            method,
            path,
            json=body,
            headers={"Authorization": f"Bearer {tokens[role]}"},
        )
        if r.status_code >= 300:
            sys.exit(f"{role} {method} {path} -> {r.status_code}: {r.text}")
        return r.json() if r.content else None

    def sign_in(name):
        r = api.post("/auth/login", data={"username": name, "password": PASSWORD})
        r.raise_for_status()
        tokens[name] = r.json()["access_token"]

    today = date.today()
    day = str(today)

    def ago(n):
        return str(today - timedelta(days=n))

    # ---- people -----------------------------------------------------------------
    db = SessionLocal()
    auth_service.bootstrap_owner(db, "owner", "owner@practice.example.com", PASSWORD)
    db.close()
    sign_in("owner")
    staff = {
        "manager": ("Meena (manager)", 1000),
        "accountant": ("Anand (accountant)", 0),
        "sales": ("Sunil (sales)", 600),
        "achari": ("Achutha (achari)", 900),
        "worker": ("Ravi (worker)", 500),
        "artisan": ("Asha (artisan)", 800),
    }
    for role, (full_name, wage) in staff.items():
        ids[role] = call(
            "owner",
            "POST",
            "/auth/register",
            {
                "username": role,
                "email": f"{role}@practice.example.com",
                "full_name": full_name,
                "role": role,
                "password": PASSWORD,
                "base_daily_wage": wage,
                "joining_date": ago(60),
            },
        )["id"]
        sign_in(role)

    call(
        "owner",
        "PUT",
        "/letters/profile",
        {"name": "PRACTICE Carving Shop", "gstin": "29ABCDE1234F1Z5"},
    )
    places = call("owner", "GET", "/plant-units/")
    place = next((p["id"] for p in places if p["code"] == "SHOP"), None)
    if not place:
        place = places[0]["id"] if places else None
    if not place:
        place = call(
            "owner",
            "POST",
            "/plant-units/",
            {
                "code": "SHOP",
                "name": "Practice shop",
                "latitude": 12.9716,
                "longitude": 77.5946,
                "radius_m": 100,
            },
        )["id"]

    where = call("owner", "GET", "/plant-units/")
    shop = next(p for p in where if p["id"] == place)
    call(
        "owner",
        "PUT",
        f"/plant-units/{place}",
        {**shop, "has_till": True, "kind": "shop"},
    )

    # ---- products and buyers ----------------------------------------------------
    items = {}
    for key, name, cost, gst in (
        ("chair", "Teak chair", 2000, 18),
        ("table", "Teak table", 8000, 18),
        ("stool", "Small stool (no GST)", 800, 0),
    ):
        items[key] = call(
            "owner",
            "POST",
            "/items/",
            {
                "name": name,
                "production_cost": cost,
                "profit_percent": 25,
                "gst_percent": gst,
                "current_stock": 20,
                "hsn_code": "9403",
            },
        )
    ramesh = call(
        "sales",
        "POST",
        "/customers/",
        {"name": "Ramesh (Bengaluru)", "phone": "9000000001"},
    )
    chennai = call(
        "sales",
        "POST",
        "/customers/",
        {
            "name": "Kumar Stores (Chennai)",
            "phone": "9000000002",
            "gstin": "33ABCDE1234F1Z5",
        },
    )

    # ---- till and counter bills -------------------------------------------------
    till = call(
        "sales",
        "POST",
        "/pos/sessions",
        {"plant_unit_id": place, "opening_float": 2000},
    )

    def bill(customer, key, qty, **extra):
        body = {
            "customer_id": customer["id"],
            "items": [{"item_id": items[key]["id"], "quantity": qty}],
            "payment_method": "cash",
            "payment_status": "paid",
        }
        body.update(extra)
        return call("sales", "POST", "/sales/", body)

    bill_chairs = bill(ramesh, "chair", 2)
    bill_table = bill(
        ramesh,
        "table",
        1,
        discount=800,
        payment_status="partial",
        payments=[{"amount": 5000, "method": "upi"}],
    )
    bill_away = bill(chennai, "chair", 1, payment_method="upi")
    bill_stool = bill(ramesh, "stool", 2)

    # ---- an order with an advance -----------------------------------------------
    order = call(
        "sales",
        "POST",
        "/orders/",
        {
            "customer_id": ramesh["id"],
            "items": [
                {"item_id": items["table"]["id"], "quantity": 1, "unit_price": 11800}
            ],
            "estimated_amount": 11800,
            "advance_paid": 0,
            "expected_delivery": str(today + timedelta(days=14)),
        },
    )

    call(
        "sales",
        "POST",
        f"/orders/{order['id']}/payments",
        {"amount": 5000, "method": "upi", "note": "advance"},
    )
    call(
        "manager",
        "POST",
        f"/pos/sessions/{till['id']}/cash",
        {"kind": "pay_out", "amount": 100, "reason": "tea"},
    )
    returned = call(
        "manager",
        "POST",
        f"/sales/{bill_chairs['id']}/returns",
        {
            "items": [{"sale_item_id": bill_chairs["items"][0]["id"], "quantity": 1}],
            "reason": "one chair came back",
            "refund_method": "cash",
        },
    )
    open_now = call("sales", "GET", f"/pos/sessions/{till['id']}")
    expected = float(open_now["report"]["expected_cash"])
    closed = call(
        "sales",
        "POST",
        f"/pos/sessions/{till['id']}/close",
        {"counted_cash": expected - 10, "note": "10 short"},
    )

    call(
        "sales",
        "POST",
        f"/sales/{bill_table['id']}/payments",
        {"amount": 6000, "method": "upi", "note": "balance"},
    )
    call(
        "manager",
        "PATCH",
        f"/orders/{order['id']}/status",
        {"status": "confirmed"},
    )
    order_bill = call("sales", "POST", f"/orders/{order['id']}/invoice", {})

    # ---- estimate ---------------------------------------------------------------
    estimate = call(
        "manager",
        "POST",
        "/estimates",
        {
            "kind": "furniture",
            "title": "Carved teak door",
            "party_name": "Temple trust",
            "lines": [
                {
                    "section": "wood",
                    "description": "Teak",
                    "quantity": 10,
                    "unit": "cft",
                    "rate": 3000,
                },
                {
                    "section": "labour",
                    "description": "Carver",
                    "quantity": 10,
                    "unit": "day",
                    "rate": 900,
                },
                {
                    "section": "hardware",
                    "description": "Hinges",
                    "quantity": 1,
                    "unit": "set",
                    "rate": 1000,
                },
            ],
            "profit_percent": 25,
            "gst_percent": 18,
        },
    )

    # ---- buying and expenses ----------------------------------------------------
    supplier = call("manager", "POST", "/suppliers/", {"name": "Mysore Timber Traders"})
    ply = call(
        "manager",
        "POST",
        "/raw-materials/",
        {"name": "Plywood sheet", "unit": "sheet", "current_price": 1000, "stock": 0},
    )
    purchase = call(
        "manager",
        "POST",
        "/purchases/",
        {
            "supplier_id": supplier["id"],
            "invoice_number": "MT-101",
            "purchase_date": day,
            "purchase_type": "raw_material",
            "items": [
                {
                    "raw_material_id": ply["id"],
                    "quantity": 5,
                    "unit_price": 1000,
                    "gst_percent": 18,
                }
            ],
        },
    )
    call("manager", "PATCH", f"/purchases/{purchase['id']}/confirm")
    call(
        "manager",
        "POST",
        f"/purchases/{purchase['id']}/payments",
        {"amount": 2000, "method": "upi"},
    )
    for category, amount, payee in (
        ("Electricity", 2400, "Power company"),
        ("Transport", 800, "Auto"),
    ):
        call(
            "manager",
            "POST",
            "/expenses/",
            {
                "spent_on": day,
                "category": category,
                "amount": amount,
                "payee": payee,
                "business": "shop",
            },
        )

    # ---- wages ------------------------------------------------------------------
    for n, status in enumerate(["present"] * 5 + ["half-day"], start=1):
        call(
            "manager",
            "POST",
            "/attendance/",
            {
                "user_id": ids["worker"],
                "date": ago(n),
                "status": status,
                "daily_wage": 500,
            },
        )
    call(
        "manager",
        "POST",
        "/payroll/advances",
        {"user_id": ids["worker"], "given_on": ago(3), "amount": 1000},
    )
    for kind, what, qty, rate in (
        ("overtime", "stayed late", 4, 100),
        ("bonus", "festival", 1, 500),
    ):
        call(
            "manager",
            "POST",
            "/payroll/work-entries",
            {
                "user_id": ids["worker"],
                "work_date": ago(1),
                "kind": kind,
                "description": what,
                "quantity": qty,
                "rate": rate,
            },
        )
    pay = call(
        "manager",
        "POST",
        "/payroll/pay",
        {"user_id": ids["worker"], "through": day, "deduction": 400},
    )

    # the other two have days worked and not yet paid, so Wages shows what is owed
    for who, wage in (("achari", 900), ("artisan", 800)):
        for n in (1, 2, 3):
            call(
                "manager",
                "POST",
                "/attendance/",
                {
                    "user_id": ids[who],
                    "date": ago(n),
                    "status": "present",
                    "daily_wage": wage,
                },
            )

    # ---- daily labour -----------------------------------------------------------
    coolie = call(
        "manager",
        "POST",
        "/labour/workers",
        {"name": "Manju (coolie)", "place_id": place, "day_rate": 700},
    )
    for n in (1, 2):
        call(
            "manager",
            "PUT",
            "/labour/days",
            {
                "worker_id": coolie["id"],
                "place_id": place,
                "work_date": ago(n),
                "portion": 1,
            },
        )
    coolie_pay = call(
        "manager",
        "POST",
        "/labour/payments",
        {"worker_id": coolie["id"], "place_id": place},
    )

    # ---- monthly salary with PF and ESI -----------------------------------------
    call(
        "manager",
        "PUT",
        f"/statutory/structure/{ids['artisan']}",
        {
            "basic": 12000,
            "hra": 4000,
            "pt_state": "Karnataka",
            "effective_from": ago(60),
        },
    )
    salary = call(
        "manager",
        "GET",
        f"/statutory/preview?user_id={ids['artisan']}&month={today:%Y-%m}&paid_days={calendar.monthrange(today.year, today.month)[1]}",
    )

    # ---- loan -------------------------------------------------------------------
    loan = call(
        "owner",
        "POST",
        "/finance/loans",
        {
            "amount": 100000,
            "interest_type": "simple",
            "rate": 2,
            "rate_basis": "per_100_month",
            "lender_name": "Uncle Suresh",
            "source": "relative",
            "taken_on": str(add_months(today, -3)),
        },
    )
    call(
        "owner",
        "POST",
        f"/finance/loans/{loan['id']}/repayments",
        {"paid_on": day, "principal": 20000, "interest": 6000},
    )

    # ---- demolition with a partner ----------------------------------------------
    building = call(
        "owner",
        "POST",
        "/demolition/buildings",
        {
            "name": "Old house, Temple Street",
            "client_kind": "private",
            "client_name": "Mrs Lakshmi",
            "direction": "we_pay",
            "agreed_amount": 100000,
            "place_id": place,
        },
    )
    base = f"/demolition/buildings/{building['id']}"
    call("owner", "POST", f"{base}/payments", {"paid_on": ago(10), "amount": 40000})
    call(
        "owner",
        "POST",
        f"{base}/costs",
        {"spent_on": ago(8), "kind": "machine", "amount": 15000},
    )
    shares = call(
        "owner", "POST", f"{base}/partners", {"name": "Gopal", "share_percent": 40}
    )
    partner = next(p for p in shares["partners"] if p["name"] == "Gopal")
    call(
        "owner",
        "POST",
        f"/demolition/partners/{partner['id']}/money",
        {"paid_on": ago(10), "amount": 20000, "direction": "in"},
    )
    door = call(
        "owner",
        "POST",
        f"{base}/recovered",
        {
            "kind": "door",
            "wood": "country_teak",
            "description": "Old carved door",
            "quantity": 1,
            "estimated_value": 90000,
        },
    )
    demo_bill = call(
        "owner",
        "POST",
        "/sales/",
        {
            "customer_id": ramesh["id"],
            "items": [{"demo_item_id": door["id"], "quantity": 1, "rate": 90000}],
            "payment_method": "bank",
            "payment_status": "paid",
        },
    )

    # ---- timber -----------------------------------------------------------------
    species = call("manager", "POST", "/timber/species", {"name": "Practice teak"})
    grade = call("manager", "POST", "/timber/grades", {"name": "Practice A"})
    lot = call(
        "manager",
        "POST",
        "/timber/lots",
        {
            "form": "sawn",
            "length_ft": 10,
            "width_in": 6,
            "thickness_in": 2,
            "species_id": species["id"],
            "grade_id": grade["id"],
            "pieces": 12,
            "place_id": place,
            "cost_total": 25000,
        },
    )
    timber_bill = call(
        "sales",
        "POST",
        "/sales/",
        {
            "customer_id": ramesh["id"],
            "items": [
                {"timber_lot_id": lot["id"], "quantity": 6, "unit": "cft", "rate": 3500}
            ],
            "payment_method": "bank",
            "payment_status": "paid",
        },
    )

    # ---- budget, books and reports ----------------------------------------------
    call(
        "owner",
        "PUT",
        "/budgets/",
        {"category": "raw_materials", "starts_on": day, "amount": 20000},
    )
    call("owner", "POST", "/finance/sync", {})

    return {
        "items": {
            k: {f: v[f] for f in ("name", "selling_price", "gst_percent")}
            for k, v in items.items()
        },
        "bill_chairs": bill_chairs,
        "bill_table": bill_table,
        "bill_away": bill_away,
        "bill_stool": bill_stool,
        "till": closed,
        "credit_note": returned,
        "order_bill": order_bill,
        "estimate": estimate,
        "purchase": purchase,
        "pay": pay,
        "coolie_pay": coolie_pay,
        "salary": salary,
        "loan": call("owner", "GET", "/finance/loans"),
        "building": call("owner", "GET", f"{base}/statement"),
        "shares": call("owner", "GET", f"{base}/partners"),
        "demo_bill": demo_bill,
        "lot": lot,
        "timber_bill": timber_bill,
        "budget": call("owner", "GET", "/budgets/current"),
        "profit": call("accountant", "GET", "/reports/profit"),
        "lines": call("accountant", "GET", "/reports/business-lines"),
        "gst": call("accountant", "GET", "/reports/gst-summary"),
        "pl": call("accountant", "GET", "/finance/profit-and-loss"),
        "balance_sheet": call("accountant", "GET", "/finance/balance-sheet"),
        "worker_pay": call("worker", "GET", "/payroll/me"),
        "achari_pay": call("achari", "GET", "/payroll/me"),
        "artisan_pay": call("artisan", "GET", "/payroll/me"),
    }


def desk_app() -> Path:
    return (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Programs"
        / "Vriksha Studios Desk"
        / "VrikshaDesk.exe"
    )


def serve() -> None:
    exe = desk_app()
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)],
        cwd=ROOT,
    )
    print(f"\nPractice server: http://127.0.0.1:{PORT}")
    print(f"Sign in as: {', '.join(ROLES)}   (password: {PASSWORD})")
    if exe.exists():
        HOME.mkdir(parents=True, exist_ok=True)
        env = dict(
            os.environ,
            API_BASE_URL=f"http://127.0.0.1:{PORT}",
            # its own folder and no saved sign-in: the real app's data stays as it is
            LOCALAPPDATA=str(HOME),
            PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
        )
        subprocess.Popen([str(exe)], env=env, cwd=HOME)
        print("The desk app is opening on the practice shop.")
    else:
        print(f"Desk app not found. Point it at http://127.0.0.1:{PORT} yourself.")
    print("Press Ctrl+C here when you have finished.\n")
    try:
        server.wait()
    except KeyboardInterrupt:
        server.terminate()


def main() -> None:
    args = set(sys.argv[1:])
    if args - {"--reset", "--seed", "--figures"}:
        sys.exit(__doc__)
    url = practice_url()
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    os.environ["ENV"] = "dev"
    os.environ["PGTZ"] = "UTC"  # the app reads the database's clock times as UTC
    # practice must never send real email, texts or uploads
    for name in ("BREVO_API_KEY", "ANTHROPIC_API_KEY", "S3_BUCKET", "EMAIL_PROVIDER"):
        os.environ[name] = ""
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if prepare_database(url, "--reset" in args):
        print("Making the practice shop...")
        figures = seed()
        if "--figures" in args:
            print(json.dumps(figures, indent=1, default=str))
    if "--seed" not in args:
        serve()


if __name__ == "__main__":
    main()
