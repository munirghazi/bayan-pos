"""Release 2k — ZATCA Phase 2: sign every invoice / credit note at issue.

tenant_settings.zatca_phase2 (+ _since) — the tenant issues Phase 2 documents: every
sale and credit note is signed by its register's EGS unit inside the issuing transaction.

zatca_documents — one row per signed document (the reporting outbox for milestone 4):
icv + pih + hash chain per EGS unit, the signed XML, the Phase 2 QR, reporting status.

Revision ID: 0035_zatca_phase2_issue
Revises: 0034_supplier_vat_consignment
Create Date: 2026-12-01
"""
import os

from alembic import op

revision = "0035_zatca_phase2_issue"
down_revision = "0034_supplier_vat_consignment"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("APP_DB_ROLE", "pos_app")
_GUC = "NULLIF(current_setting('app.current_tenant', true), '')::integer"


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_settings ADD COLUMN IF NOT EXISTS zatca_phase2 boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE tenant_settings ADD COLUMN IF NOT EXISTS zatca_phase2_since timestamptz")

    op.execute(f"""CREATE TABLE IF NOT EXISTS zatca_documents (
        id serial PRIMARY KEY,
        tenant_id integer NOT NULL DEFAULT {_GUC} REFERENCES tenants(id) ON DELETE CASCADE,
        egs_id integer NOT NULL REFERENCES zatca_egs(id),
        register_id integer REFERENCES registers(id),
        environment varchar(12) NOT NULL,
        doc_kind varchar(10) NOT NULL CHECK (doc_kind IN ('invoice','credit','debit')),
        sale_id integer REFERENCES sales(id),
        return_id integer REFERENCES returns(id),
        number varchar(40) NOT NULL,
        uuid uuid NOT NULL,
        icv integer NOT NULL,
        pih varchar(100) NOT NULL,
        invoice_hash varchar(100) NOT NULL,
        signed_xml text NOT NULL,
        qr text NOT NULL,
        total numeric(14,2) NOT NULL,
        vat numeric(14,2) NOT NULL,
        status varchar(12) NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','reported','warning','rejected','failed')),
        attempts integer NOT NULL DEFAULT 0,
        last_attempt_at timestamptz,
        reported_at timestamptz,
        last_response jsonb,
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_zatca_documents_chain ON zatca_documents (egs_id, icv)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_zatca_documents_sale ON zatca_documents (sale_id) "
               "WHERE sale_id IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_zatca_documents_return ON zatca_documents (return_id) "
               "WHERE return_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_zatca_documents_outbox ON zatca_documents (status, created_at) "
               "WHERE status IN ('pending','failed')")
    op.execute("CREATE INDEX IF NOT EXISTS ix_zatca_documents_tenant ON zatca_documents (tenant_id)")

    op.execute(f"GRANT SELECT, INSERT, UPDATE ON zatca_documents TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE zatca_documents_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE zatca_documents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE zatca_documents FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON zatca_documents")
    op.execute(f"CREATE POLICY tenant_isolation ON zatca_documents "
               f"USING (tenant_id = {_GUC}) WITH CHECK (tenant_id = {_GUC})")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS zatca_documents")
    op.execute("ALTER TABLE tenant_settings DROP COLUMN IF EXISTS zatca_phase2_since")
    op.execute("ALTER TABLE tenant_settings DROP COLUMN IF EXISTS zatca_phase2")
