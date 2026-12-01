"""Release 2m.1 — consignors.odoo_name: the supplier's name as written in Odoo.

Filled automatically the first time an Odoo vendor is matched to a consignor during
an import, editable on the consignor, and used to match every later import.

Revision ID: 0036_consignor_odoo_name
Revises: 0035_zatca_phase2_issue
Create Date: 2026-12-01
"""
from alembic import op

revision = "0036_consignor_odoo_name"
down_revision = "0035_zatca_phase2_issue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE consignors ADD COLUMN IF NOT EXISTS odoo_name varchar(200)")


def downgrade() -> None:
    op.execute("ALTER TABLE consignors DROP COLUMN IF EXISTS odoo_name")
