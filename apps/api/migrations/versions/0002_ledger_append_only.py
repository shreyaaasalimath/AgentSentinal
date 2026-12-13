"""Evidence ledger append-only enforcement.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ledger_guard() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            -- Retention purge is the only allowed delete path and must set this GUC in the same transaction.
            IF current_setting('agentsentinel.retention_purge', true) = 'on' THEN
              RETURN OLD;
            END IF;
            RAISE EXCEPTION 'ledger_events is append-only (delete refused)';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF NEW.redacted = true AND OLD.redacted = false AND NEW.payload IS NULL
               AND NEW.hash = OLD.hash AND NEW.prev_hash = OLD.prev_hash AND NEW.seq = OLD.seq
               AND NEW.payload_digest = OLD.payload_digest AND NEW.event_type = OLD.event_type
               AND NEW.tenant_id = OLD.tenant_id AND NEW.created_at = OLD.created_at
               AND NEW.actor_id = OLD.actor_id AND NEW.actor_type = OLD.actor_type THEN
              RETURN NEW;
            END IF;
            RAISE EXCEPTION 'ledger_events is append-only (only digest-preserving redaction allowed)';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER ledger_events_guard BEFORE UPDATE OR DELETE ON ledger_events
          FOR EACH ROW EXECUTE FUNCTION ledger_guard();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS ledger_events_guard ON ledger_events; DROP FUNCTION IF EXISTS ledger_guard();")
