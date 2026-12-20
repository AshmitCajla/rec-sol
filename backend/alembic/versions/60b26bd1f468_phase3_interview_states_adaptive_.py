"""phase3 interview states adaptive tracking

Revision ID: 60b26bd1f468
Revises: 2b5ce18a2c45
Create Date: 2026-12-20 11:15:13.059961
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '60b26bd1f468'
down_revision: Union[str, None] = '2b5ce18a2c45'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_STATES = ("INVITED", "ACTIVE", "SPEAKING", "RECONNECTING", "FAILED")
# Downgrade maps new states onto the closest pre-phase-3 state.
LEGACY = {"INVITED": "CREATED", "ACTIVE": "LISTENING", "SPEAKING": "LISTENING", "RECONNECTING": "PAUSED",
          "FAILED": "PAUSED"}


def upgrade() -> None:
    # Committed separately so the backfill below can use the new values.
    with op.get_context().autocommit_block():
        for value in NEW_STATES:
            op.execute(f"ALTER TYPE conversationstate ADD VALUE IF NOT EXISTS '{value}'")
    op.add_column('conversations', sa.Column('current_clarifications', sa.Integer(), server_default='0', nullable=False))
    op.add_column('conversations', sa.Column('claim_probes', sa.Integer(), server_default='0', nullable=False))
    op.add_column('conversations', sa.Column('probed_claims', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.add_column('conversations', sa.Column('state_log', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.add_column('conversations', sa.Column('failure_reason', sa.String(length=300), nullable=True))
    op.add_column('evaluation_evidence', sa.Column('attempts', sa.Integer(), nullable=True))
    # Disconnected mid-interview used to be recorded as PAUSED without a reason; it is now RECONNECTING.
    op.execute("UPDATE conversations SET state = 'RECONNECTING' WHERE state = 'PAUSED' AND paused_reason IS NULL")
    op.execute("UPDATE conversations c SET state = 'INVITED' FROM candidates k "
               "WHERE k.id = c.candidate_id AND c.state = 'CREATED' AND k.invited_at IS NOT NULL")


def downgrade() -> None:
    # Enum values cannot be dropped without recreating the type; they stay but are no longer used.
    for new, old in LEGACY.items():
        op.execute(f"UPDATE conversations SET state = '{old}' WHERE state = '{new}'")
    op.drop_column('evaluation_evidence', 'attempts')
    op.drop_column('conversations', 'failure_reason')
    op.drop_column('conversations', 'state_log')
    op.drop_column('conversations', 'probed_claims')
    op.drop_column('conversations', 'claim_probes')
    op.drop_column('conversations', 'current_clarifications')
    # ### end Alembic commands ###
