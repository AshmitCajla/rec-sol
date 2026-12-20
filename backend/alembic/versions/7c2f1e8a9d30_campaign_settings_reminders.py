"""campaign settings (department, location, language, invite expiry, reminder rules) and reminder tracking

Revision ID: 7c2f1e8a9d30
Revises: 0b7e3c9d2a41
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "7c2f1e8a9d30"
down_revision = "0b7e3c9d2a41"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive only: the running version ignores the new columns, so a rolling deploy is safe.
    op.add_column("interviews", sa.Column("department", sa.String(120)))
    op.add_column("interviews", sa.Column("location", sa.String(120)))
    op.add_column("interviews", sa.Column("language", sa.String(10), nullable=False, server_default="en-IN"))
    op.add_column("interviews", sa.Column("invite_expiry_days", sa.Integer()))
    op.add_column("interviews", sa.Column("reminder_rules", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.add_column("candidates", sa.Column("reminders_sent", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("candidates", sa.Column("last_reminder_at", sa.DateTime(timezone=True)))
    op.add_column("candidates", sa.Column("deadline_reminded_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    for c in ("deadline_reminded_at", "last_reminder_at", "reminders_sent"):
        op.drop_column("candidates", c)
    for c in ("reminder_rules", "invite_expiry_days", "language", "location", "department"):
        op.drop_column("interviews", c)
