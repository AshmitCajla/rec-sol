"""interview templates

Revision ID: 9e4d2b7c1f55
Revises: 7c2f1e8a9d30
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "9e4d2b7c1f55"
down_revision = "7c2f1e8a9d30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "interview_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("payload", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_interview_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("interviews.id", ondelete="SET NULL")),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_interview_templates_org_id", "interview_templates", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_interview_templates_org_id", "interview_templates")
    op.drop_table("interview_templates")
