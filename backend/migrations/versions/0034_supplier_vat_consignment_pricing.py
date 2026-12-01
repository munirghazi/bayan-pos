"""Release 2j — supplier VAT status + consignment pricing models and statements.

suppliers
  * vat_registered      — the supplier charges VAT (needs a verified VAT certificate);
                          back-filled true where a VAT certificate is on file
  * registration_type   — cr | freelance | individual: which registration document
                          is required (CR, freelance certificate, none)
consignors
  * every consignor is backed by a supplier (VAT status, documents live there):
    consignors without one get a supplier of the same name
  * default_pricing_model — percent | fixed
consignment_items
  * pricing_model       — percent: the supplier gets (100 - commission)% of the retail
                          price BEFORE VAT; fixed: the supplier gets supplier_price per unit
  * supplier_price      — agreed price per unit, before the supplier's VAT
consignment_ledger (one row per sale line / credit-note line / payout / return)
  * qty, retail_gross, retail_net, supplier_net, supplier_vat, vat_registered
  * accrual_id + return_id on reversals (customer returns of consigned goods)
  * doc_type / doc_number / doc_date on payouts (the supplier's invoice or receipt)
return_items.consignment_item_id — which consigned lot a credit-note line returns to

Revision ID: 0034_supplier_vat_consignment
Revises: 0033_zatca_egs
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0034_supplier_vat_consignment"
down_revision = "0033_zatca_egs"
branch_labels = None
depends_on = None

_TOUCH = ("suppliers", "supplier_documents", "consignors")


def _forced(bind, tables):
    rows = bind.execute(sa.text(
        "SELECT relname FROM pg_class WHERE relkind='r' AND relforcerowsecurity "
        "AND relnamespace='public'::regnamespace")).scalars().all()
    return [t for t in tables if t in set(rows)]


def upgrade() -> None:
    bind = op.get_bind()

    op.execute("ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS vat_registered boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS registration_type varchar(12) NOT NULL DEFAULT 'cr'")
    op.execute("ALTER TABLE suppliers DROP CONSTRAINT IF EXISTS ck_suppliers_registration_type")
    op.execute("ALTER TABLE suppliers ADD CONSTRAINT ck_suppliers_registration_type "
               "CHECK (registration_type IN ('cr','freelance','individual'))")

    op.execute("ALTER TABLE consignors ADD COLUMN IF NOT EXISTS default_pricing_model varchar(8) "
               "NOT NULL DEFAULT 'percent'")
    op.execute("ALTER TABLE consignors DROP CONSTRAINT IF EXISTS ck_consignors_pricing")
    op.execute("ALTER TABLE consignors ADD CONSTRAINT ck_consignors_pricing "
               "CHECK (default_pricing_model IN ('percent','fixed'))")

    op.execute("ALTER TABLE consignment_items ADD COLUMN IF NOT EXISTS pricing_model varchar(8) "
               "NOT NULL DEFAULT 'percent'")
    op.execute("ALTER TABLE consignment_items ADD COLUMN IF NOT EXISTS supplier_price numeric(12,2)")
    op.execute("ALTER TABLE consignment_items DROP CONSTRAINT IF EXISTS ck_consignment_items_pricing")
    op.execute("ALTER TABLE consignment_items ADD CONSTRAINT ck_consignment_items_pricing CHECK ("
               "(pricing_model = 'percent') OR (pricing_model = 'fixed' AND supplier_price IS NOT NULL "
               "AND supplier_price >= 0))")

    for col, typ in (("qty", "numeric(14,3)"), ("retail_gross", "numeric(12,2)"),
                     ("retail_net", "numeric(12,2)"), ("supplier_net", "numeric(12,2)"),
                     ("supplier_vat", "numeric(12,2)"), ("vat_registered", "boolean"),
                     ("accrual_id", "integer REFERENCES consignment_ledger(id)"),
                     ("return_id", "integer REFERENCES returns(id)"),
                     ("doc_type", "varchar(20)"), ("doc_number", "varchar(60)"), ("doc_date", "date")):
        op.execute(f"ALTER TABLE consignment_ledger ADD COLUMN IF NOT EXISTS {col} {typ}")
    op.execute("CREATE INDEX IF NOT EXISTS ix_consignment_ledger_accrual ON consignment_ledger (accrual_id) "
               "WHERE accrual_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_consignment_ledger_consignor_date "
               "ON consignment_ledger (consignor_id, created_at)")

    op.execute("ALTER TABLE return_items ADD COLUMN IF NOT EXISTS consignment_item_id integer "
               "REFERENCES consignment_items(id)")

    # ---- back-fill (owner role must see every tenant's rows)
    forced = _forced(bind, _TOUCH)
    for t in forced:
        op.execute(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY")
    op.execute("""UPDATE suppliers s SET vat_registered = true
                  WHERE EXISTS (SELECT 1 FROM supplier_documents d
                                WHERE d.supplier_id = s.id AND d.doc_type = 'vat')""")
    op.execute("""WITH missing AS (
                      SELECT id, tenant_id, name FROM consignors WHERE supplier_id IS NULL),
                  created AS (
                      INSERT INTO suppliers (tenant_id, name, is_active, created_at)
                      SELECT tenant_id, name, true, now() FROM missing
                      RETURNING id, tenant_id, name)
                  UPDATE consignors c SET supplier_id = (
                      SELECT cr.id FROM created cr
                      WHERE cr.tenant_id = c.tenant_id AND cr.name = c.name
                      ORDER BY cr.id LIMIT 1)
                  WHERE c.supplier_id IS NULL""")
    for t in forced:
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("ALTER TABLE return_items DROP COLUMN IF EXISTS consignment_item_id")
    for col in ("qty", "retail_gross", "retail_net", "supplier_net", "supplier_vat", "vat_registered",
                "accrual_id", "return_id", "doc_type", "doc_number", "doc_date"):
        op.execute(f"ALTER TABLE consignment_ledger DROP COLUMN IF EXISTS {col}")
    op.execute("ALTER TABLE consignment_items DROP CONSTRAINT IF EXISTS ck_consignment_items_pricing")
    op.execute("ALTER TABLE consignment_items DROP COLUMN IF EXISTS pricing_model")
    op.execute("ALTER TABLE consignment_items DROP COLUMN IF EXISTS supplier_price")
    op.execute("ALTER TABLE consignors DROP CONSTRAINT IF EXISTS ck_consignors_pricing")
    op.execute("ALTER TABLE consignors DROP COLUMN IF EXISTS default_pricing_model")
    op.execute("ALTER TABLE suppliers DROP CONSTRAINT IF EXISTS ck_suppliers_registration_type")
    op.execute("ALTER TABLE suppliers DROP COLUMN IF EXISTS registration_type")
    op.execute("ALTER TABLE suppliers DROP COLUMN IF EXISTS vat_registered")
