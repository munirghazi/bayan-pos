"""Release 2n — reports centre.

* sale_items.line_cost / return_items.line_cost — the cost of the line at issue time
  (owned goods: moving-average cost × base quantity; consigned goods: the supplier's
  due before VAT). Written once on insert; the rows stay immutable.
* users.permissions — report categories: users who could open reports get the sales and
  inventory report categories; the finance category is granted by an admin explicitly.
* report_schedules — reports e-mailed on a schedule (forced RLS).

Revision ID: 0037_reports_center
Revises: 0036_consignor_odoo_name
Create Date: 2026-12-03
"""
import os

from alembic import op

revision = "0037_reports_center"
down_revision = "0036_consignor_odoo_name"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("APP_DB_ROLE", "pos_app")
_GUC = "NULLIF(current_setting('app.current_tenant', true), '')::integer"


def upgrade() -> None:
    op.execute("ALTER TABLE sale_items ADD COLUMN IF NOT EXISTS line_cost numeric(14,3)")
    op.execute("ALTER TABLE return_items ADD COLUMN IF NOT EXISTS line_cost numeric(14,3)")

    forced = op.get_bind().exec_driver_sql(
        "SELECT relforcerowsecurity FROM pg_class WHERE relname='users'").scalar()
    if forced:
        op.execute("ALTER TABLE users NO FORCE ROW LEVEL SECURITY")
    op.execute("""UPDATE users
                  SET permissions = permissions || '["reports_sales","reports_inventory"]'::jsonb
                  WHERE permissions IS NOT NULL AND permissions ? 'reports'
                    AND NOT permissions ? 'reports_sales'""")
    if forced:
        op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")

    op.execute(f"""CREATE TABLE IF NOT EXISTS report_schedules (
        id serial PRIMARY KEY,
        tenant_id integer NOT NULL DEFAULT {_GUC} REFERENCES tenants(id) ON DELETE CASCADE,
        name varchar(120) NOT NULL,
        report_key varchar(40) NOT NULL,
        params jsonb NOT NULL DEFAULT '{{}}'::jsonb,
        period varchar(20) NOT NULL DEFAULT 'yesterday',
        frequency varchar(10) NOT NULL CHECK (frequency IN ('daily','weekly','monthly')),
        weekday integer CHECK (weekday BETWEEN 0 AND 6),
        month_day integer CHECK (month_day BETWEEN 1 AND 28),
        send_hour integer NOT NULL DEFAULT 7 CHECK (send_hour BETWEEN 0 AND 23),
        formats varchar(10) NOT NULL DEFAULT 'pdf' CHECK (formats IN ('pdf','xlsx','both')),
        recipients jsonb NOT NULL DEFAULT '[]'::jsonb,
        is_active boolean NOT NULL DEFAULT true,
        next_run_at timestamptz,
        last_run_at timestamptz,
        last_status varchar(10),
        last_error text,
        created_by integer REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_report_schedules_due ON report_schedules (next_run_at) "
               "WHERE is_active")
    op.execute("CREATE INDEX IF NOT EXISTS ix_report_schedules_tenant ON report_schedules (tenant_id)")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON report_schedules TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE report_schedules_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE report_schedules ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE report_schedules FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON report_schedules")
    op.execute(f"CREATE POLICY tenant_isolation ON report_schedules "
               f"USING (tenant_id = {_GUC}) WITH CHECK (tenant_id = {_GUC})")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS report_schedules")
    op.execute("ALTER TABLE return_items DROP COLUMN IF EXISTS line_cost")
    op.execute("ALTER TABLE sale_items DROP COLUMN IF EXISTS line_cost")
