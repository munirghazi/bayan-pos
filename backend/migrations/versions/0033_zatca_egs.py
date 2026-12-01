"""Release 2i — ZATCA Phase 2: one EGS unit (e-invoice generation solution) per register.

zatca_egs — per register: environment, onboarding status, the unit's private key
and its compliance / production CSIDs (all Fernet-encrypted with a key derived
from SECRET_KEY), certificate expiry, and the invoice counter (ICV) + hash chain
(PIH) that milestone 3 will advance with every signed document.

A renewal (or a move from simulation to production) works on pending_key_enc +
ccsid_enc; the unit keeps signing with its current key/production CSID until the
new production CSID is issued, then the pending key replaces it.

status: new -> compliance (compliance CSID obtained, checks pending/failed)
            -> active (production CSID obtained)   ; failed = last attempt failed

Revision ID: 0033_zatca_egs
Revises: 0032_user_permissions
Create Date: 2026-12-01
"""
import os

from alembic import op

revision = "0033_zatca_egs"
down_revision = "0032_user_permissions"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("APP_DB_ROLE", "pos_app")
_GUC = "NULLIF(current_setting('app.current_tenant', true), '')::integer"


def upgrade() -> None:
    op.execute(f"""CREATE TABLE IF NOT EXISTS zatca_egs (
        id serial PRIMARY KEY,
        tenant_id integer NOT NULL DEFAULT {_GUC} REFERENCES tenants(id) ON DELETE CASCADE,
        register_id integer NOT NULL REFERENCES registers(id) ON DELETE CASCADE,
        environment varchar(12) NOT NULL CHECK (environment IN ('sandbox','simulation','production')),
        status varchar(12) NOT NULL DEFAULT 'new'
               CHECK (status IN ('new','compliance','active','failed')),
        common_name varchar(64) NOT NULL,
        serial_number varchar(64) NOT NULL,
        private_key_enc text,
        pending_key_enc text,
        pending_environment varchar(12),
        csr text,
        ccsid_enc text,
        compliance_request_id varchar(40),
        pcsid_enc text,
        cert_serial varchar(80),
        cert_expires_at timestamptz,
        icv integer NOT NULL DEFAULT 0,
        last_hash varchar(100),
        last_error text,
        last_result jsonb,
        onboarded_at timestamptz,
        onboarded_by integer REFERENCES users(id),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_zatca_egs_register ON zatca_egs (register_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_zatca_egs_tenant ON zatca_egs (tenant_id)")

    op.execute(f"GRANT SELECT, INSERT, UPDATE ON zatca_egs TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE zatca_egs_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE zatca_egs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE zatca_egs FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON zatca_egs")
    op.execute(f"CREATE POLICY tenant_isolation ON zatca_egs "
               f"USING (tenant_id = {_GUC}) WITH CHECK (tenant_id = {_GUC})")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS zatca_egs")
