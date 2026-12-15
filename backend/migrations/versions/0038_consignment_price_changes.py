"""Release 2o — consignment selling-price changes (manual or from an Odoo export), logged.

Revision ID: 0038_consignment_price_changes
Revises: 0037_reports_center
Create Date: 2026-12-15
"""
import os

from alembic import op

revision = "0038_consignment_price_changes"
down_revision = "0037_reports_center"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("APP_DB_ROLE", "pos_app")
_GUC = "NULLIF(current_setting('app.current_tenant', true), '')::integer"


def upgrade() -> None:
    op.execute(f"""CREATE TABLE IF NOT EXISTS consignment_price_changes (
        id serial PRIMARY KEY,
        tenant_id integer NOT NULL DEFAULT {_GUC} REFERENCES tenants(id) ON DELETE CASCADE,
        consignment_item_id integer NOT NULL REFERENCES consignment_items(id) ON DELETE CASCADE,
        consignor_id integer NOT NULL REFERENCES consignors(id) ON DELETE CASCADE,
        qty_remaining numeric(14,3),
        old_unit_price numeric(12,2) NOT NULL,
        new_unit_price numeric(12,2) NOT NULL,
        old_supplier_price numeric(12,2),
        new_supplier_price numeric(12,2),
        source varchar(10) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','odoo')),
        note text,
        changed_by integer REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cpc_item ON consignment_price_changes (consignment_item_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cpc_tenant ON consignment_price_changes (tenant_id)")
    op.execute(f"GRANT SELECT, INSERT ON consignment_price_changes TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE consignment_price_changes_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE consignment_price_changes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE consignment_price_changes FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON consignment_price_changes")
    op.execute(f"CREATE POLICY tenant_isolation ON consignment_price_changes "
               f"USING (tenant_id = {_GUC}) WITH CHECK (tenant_id = {_GUC})")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS consignment_price_changes")
