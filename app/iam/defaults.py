"""The built-in roles. They reproduce what the old UserRole lists allowed, module by module.

Seeded into the database by the migration; also the fallback if a row is missing.
Only converted modules appear here - add a role's new actions when a module moves over.
"""

ALLOW_ALL = [{"effect": "Allow", "actions": ["*"], "resources": ["*"]}]


def _allow(*actions):
    return [{"effect": "Allow", "actions": list(actions), "resources": ["*"]}]


PAYMASTER = (
    "payroll:summary:read",
    "payroll:entry:write",
    "payroll:advance:write",
    "payroll:payment:create",
    "payroll:records:read_all",
)
ATTENDANCE_DESK = ("attendance:record:write", "attendance:record:read_all")
ATTENDANCE_BOSS = ATTENDANCE_DESK + (
    "attendance:record:edit",
    "attendance:presence:mark",
)

SALES_DESK = (
    "pos:till:open",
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
SALES_BOSS = SALES_DESK + (
    "pos:till:cash_move",
    "pos:till:manage",
    "sales:sale:edit",
    "sales:sale:return",
    "sales:payment:void",
    "sales:estimate:read",
    "sales:estimate:write",
    "sales:order:update",
    "sales:order:delete",
    "sales:customer:delete",
    "purchases:purchase:create",
    "purchases:purchase:confirm",
    "purchases:purchase:cancel",
)

BOARD = ("tasks:task:work",)  # every role that does the shop's work

FLOOR_VIEW = ("items:item:read", "attendance:record:read_own")
PRODUCTION_BOSS = (
    "production:job:create",
    "production:job:read",
    "production:job:assign",
    "production:job:run",
    "production:job:cancel",
    "bom:entry:read",
    "items:item:read",
    "attendance:record:read_own",
    "items:cost:read",
    "items:item:write",
    "items:stock:adjust",
    "inventory:raw_material:read",
    "inventory:raw_material:write",
    "inventory:raw_material:adjust",
    "inventory:stock_location:view",
    "inventory:stock_location:transfer",
    "inventory:master:read",
    "inventory:master:write",
    "machines:machine:read",
    "machines:machine:write",
    "machines:tool:view",
    "machines:tool:manage",
)
ACHARI = (
    "production:job:read",
    "bom:entry:read",
    "bom:entry:write",
    "lab:part:read",
    "items:item:read",
    "attendance:record:read_own",
    "machines:tool:view",
)

LAB_BOSS = (
    "lab:part:read",
    "lab:part:edit",
    "scans:job:work",
    "scans:job:process",
    "expenses:expense:write",
    "assets:file:read",
    "assets:file:read_all",
    "assets:file:write",
)
ARTISAN = (
    "lab:part:read",
    "restoration:project:access",
    "scans:job:work",
    "assets:file:read",
)

DOCS_DESK = ("letters:quotation:issue", "letters:order_confirmation:issue")
DOCS_BOSS = DOCS_DESK + (
    "letters:terms:write",
    "letters:purchase_receipt:issue",
    "letters:purchase_order:issue",
    "budgets:budget:read",
    "reports:report:read",
    "reports:dashboard:read",
)

PEOPLE_DESK = ("people:user:read",)
PEOPLE_BOSS = PEOPLE_DESK + (
    "people:user:read_pay",
    "people:signature:write",
    "comments:comment:review",
    "site:content:manage",
    "site:stats:read",
    "site:journal:write",
)

# HR: everyone may ask for leave; the manager runs leave, shifts, holidays and reads
# wage history and staff documents; changing pay, deleting documents and offboarding
# stay with the owner.
LEAVE_SELF = ("leave:request:create",)
HR_BOSS = LEAVE_SELF + (
    "letters:payslip:issue",
    "people:user:id_card",
    "leave:request:read_all",
    "leave:request:approve",
    "leave:balance:read_all",
    "shifts:shift:manage",
    "holidays:holiday:manage",
    "people:wage:history_read",
    "people:user:read_documents",
)

TIMBER_VIEW = ("timber:lot:read",)
TIMBER_BOSS = TIMBER_VIEW + (
    "timber:lot:receive",
    "timber:lot:move",
    "timber:lot:issue",
    "timber:master:write",
)

STATUTORY_BOSS = ("statutory:payroll:read", "statutory:structure:write")

SAFETY_BOSS = ("safety:incident:read", "safety:incident:write")

LABOUR_BOSS = (
    "labour:casual:read",
    "labour:casual:mark",
    "labour:casual:write",
    "labour:casual:pay",
)

# An outside accountant or CA: looks at everything about money, changes none of it.
ACCOUNTANT_VIEW = (
    "finance:ledger:read",
    "finance:balance_sheet:read",
    "reports:report:read",
    "reports:dashboard:read",
    "budgets:budget:read",
    "sales:sale:read",
    "sales:order:read",
    "sales:invoice:read",
    "sales:credit_note:read",
    "sales:customer:read",
    "sales:estimate:read",
    "purchases:purchase:read",
    "inventory:master:read",
    "items:item:read",
    "items:cost:read",
    "expenses:expense:read",
    "payroll:summary:read",
    "payroll:records:read_all",
    "statutory:payroll:read",
    "demolition:building:read",
    "labour:casual:read",
)

SYSTEM_ROLES = {
    "owner": ("Owner", ALLOW_ALL),
    "manager": (
        "Manager",
        _allow(
            "finance:ledger:read",
            "iam:role:read",
            "iam:role:write",
            "iam:user_role:assign",
            *PAYMASTER,
            *ATTENDANCE_BOSS,
            *SALES_BOSS,
            *PRODUCTION_BOSS,
            *LAB_BOSS,
            *DOCS_BOSS,
            *PEOPLE_BOSS,
            *HR_BOSS,
            *TIMBER_BOSS,
            *STATUTORY_BOSS,
            *LABOUR_BOSS,
            *SAFETY_BOSS,
            *BOARD,
        ),
    ),
    "accountant": ("Accountant / CA", _allow(*ACCOUNTANT_VIEW, *LEAVE_SELF)),
    "sales": (
        "Sales",
        _allow(
            *ATTENDANCE_DESK,
            *SALES_DESK,
            *FLOOR_VIEW,
            "inventory:stock_location:view",
            *DOCS_DESK,
            *PEOPLE_DESK,
            *LEAVE_SELF,
            *BOARD,
        ),
    ),
    "achari": ("Achari", _allow(*ACHARI, *TIMBER_VIEW, *LEAVE_SELF, *BOARD)),
    "worker": ("Worker", _allow(*FLOOR_VIEW, "lab:part:read", *LEAVE_SELF, *BOARD)),
    "artisan": ("Artisan", _allow(*FLOOR_VIEW, *ARTISAN, *LEAVE_SELF, *BOARD)),
}


def document(statements):
    return {"version": 1, "statements": statements}
