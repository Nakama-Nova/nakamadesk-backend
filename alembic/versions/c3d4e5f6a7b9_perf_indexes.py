"""Add performance indexes for activity_log, orders, sales, and inventory_movements

Revision ID: c3d4e5f6a7b9
Revises: b2c3d4e5f6a8
Create Date: 2026-12-27
"""

from alembic import op

revision = "c3d4e5f6a7b9"
down_revision = "b2c3d4e5f6a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_activity_log_at", "activity_log", ["at"], if_not_exists=True)
    op.create_index(
        "ix_orders_customer_created",
        "orders",
        ["customer_id", "created_at"],
        if_not_exists=True,
    )
    op.create_index("ix_orders_status", "orders", ["status"], if_not_exists=True)
    op.create_index(
        "ix_sales_invoice_date", "sales", ["invoice_date"], if_not_exists=True
    )
    op.create_index(
        "ix_inventory_movements_item_created",
        "inventory_movements",
        ["item_id", "created_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_inventory_movements_item_created",
        table_name="inventory_movements",
        if_exists=True,
    )
    op.drop_index("ix_sales_invoice_date", table_name="sales", if_exists=True)
    op.drop_index("ix_orders_status", table_name="orders", if_exists=True)
    op.drop_index("ix_orders_customer_created", table_name="orders", if_exists=True)
    op.drop_index("ix_activity_log_at", table_name="activity_log", if_exists=True)
