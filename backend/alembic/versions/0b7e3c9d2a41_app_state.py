"""app_state: deployment-wide facts (media encryption key fingerprint)

Revision ID: 0b7e3c9d2a41
Revises: f59d8a561297
"""
from alembic import op
import sqlalchemy as sa

revision = "0b7e3c9d2a41"
down_revision = "f59d8a561297"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_state",
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("app_state")
