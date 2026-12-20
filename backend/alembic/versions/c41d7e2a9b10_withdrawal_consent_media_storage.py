"""withdrawal and consent states, consent records, media segments in object storage, team invitations

Revision ID: c41d7e2a9b10
Revises: 1e283418cca6
Create Date: 2026-12-20 13:30:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'c41d7e2a9b10'
down_revision: Union[str, None] = '1e283418cca6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_STATES = ("SETUP", "READY", "WITHDRAWN", "DECLINED")
LEGACY_STATE = {"SETUP": "CONSENT", "READY": "CONSENT", "WITHDRAWN": "COMPLETED", "DECLINED": "FAILED"}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for value in NEW_STATES:
            op.execute(f"ALTER TYPE conversationstate ADD VALUE IF NOT EXISTS '{value}'")
        op.execute("ALTER TYPE candidatestatus ADD VALUE IF NOT EXISTS 'WITHDRAWN'")

    op.add_column('users', sa.Column('token_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('interviews', sa.Column('question_mode', sa.String(length=20), server_default='adaptive', nullable=False))
    op.add_column('candidates', sa.Column('consent_withdrawn_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('candidates', sa.Column('consent_policy_version', sa.String(length=40), nullable=True))
    op.add_column('conversations', sa.Column('termination_reason', sa.String(length=50), nullable=True))
    op.add_column('conversations', sa.Column('terminated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('conversations', sa.Column('adaptive_state', postgresql.JSONB(astext_type=sa.Text()),
                                             server_default='{}', nullable=False))
    op.execute("UPDATE conversations SET termination_reason = 'completed' WHERE state = 'COMPLETED'")
    op.execute("UPDATE conversations SET termination_reason = 'failed' WHERE state = 'FAILED'")

    op.create_table(
        'recording_segments',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('candidate_id', sa.UUID(), nullable=False),
        sa.Column('org_id', sa.UUID(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('segment', sa.BigInteger(), nullable=False),
        sa.Column('mime', sa.String(length=100), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_chunk_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='recording', nullable=False),
        sa.Column('chunks', sa.Integer(), server_default='0', nullable=False),
        sa.Column('bytes', sa.BigInteger(), server_default='0', nullable=False),
        sa.Column('retention_days', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deletion_reason', sa.String(length=40), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id']),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('candidate_id', 'kind', 'segment', name='uq_recording_segment'),
    )
    op.create_index(op.f('ix_recording_segments_candidate_id'), 'recording_segments', ['candidate_id'], unique=False)
    op.create_index(op.f('ix_recording_segments_org_id'), 'recording_segments', ['org_id'], unique=False)
    op.create_index(op.f('ix_recording_segments_status'), 'recording_segments', ['status'], unique=False)
    op.create_index(op.f('ix_recording_segments_expires_at'), 'recording_segments', ['expires_at'], unique=False)

    op.alter_column('recording_chunks', 'data', existing_type=sa.LargeBinary(), nullable=True)
    op.add_column('recording_chunks', sa.Column('storage_key', sa.String(length=300), nullable=True))
    op.add_column('recording_chunks', sa.Column('segment_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_recording_chunks_segment', 'recording_chunks', 'recording_segments', ['segment_id'], ['id'])
    op.create_index(op.f('ix_recording_chunks_segment_id'), 'recording_chunks', ['segment_id'], unique=False)

    op.create_table(
        'consent_records',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('candidate_id', sa.UUID(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('method', sa.String(length=20), nullable=False),
        sa.Column('policy_version', sa.String(length=40), nullable=False),
        sa.Column('disclosure_sha256', sa.String(length=64), nullable=False),
        sa.Column('disclosure', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('utterance', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_consent_records_candidate_id'), 'consent_records', ['candidate_id'], unique=False)

    op.create_table(
        'team_invitations',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('org_id', sa.UUID(), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('role', postgresql.ENUM('ADMIN', 'RECRUITER', name='userrole', create_type=False), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('invited_by', sa.UUID(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.ForeignKeyConstraint(['invited_by'], ['users.id']),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(op.f('ix_team_invitations_org_id'), 'team_invitations', ['org_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_team_invitations_org_id'), table_name='team_invitations')
    op.drop_table('team_invitations')
    op.drop_index(op.f('ix_consent_records_candidate_id'), table_name='consent_records')
    op.drop_table('consent_records')
    op.drop_index(op.f('ix_recording_chunks_segment_id'), table_name='recording_chunks')
    op.drop_constraint('fk_recording_chunks_segment', 'recording_chunks', type_='foreignkey')
    op.drop_column('recording_chunks', 'segment_id')
    op.drop_column('recording_chunks', 'storage_key')
    # Object-storage chunks have no bytes in Postgres; drop them so the NOT NULL constraint can return.
    op.execute("DELETE FROM recording_chunks WHERE data IS NULL")
    op.alter_column('recording_chunks', 'data', existing_type=sa.LargeBinary(), nullable=False)
    for ix in ('expires_at', 'status', 'org_id', 'candidate_id'):
        op.drop_index(op.f(f'ix_recording_segments_{ix}'), table_name='recording_segments')
    op.drop_table('recording_segments')
    # Enum values cannot be dropped; rows move to the closest earlier state.
    for new, old in LEGACY_STATE.items():
        op.execute(f"UPDATE conversations SET state = '{old}' WHERE state = '{new}'")
    op.execute("UPDATE candidates SET status = 'COMPLETED' WHERE status = 'WITHDRAWN'")
    op.drop_column('conversations', 'adaptive_state')
    op.drop_column('conversations', 'terminated_at')
    op.drop_column('conversations', 'termination_reason')
    op.drop_column('candidates', 'consent_policy_version')
    op.drop_column('candidates', 'consent_withdrawn_at')
    op.drop_column('interviews', 'question_mode')
    op.drop_column('users', 'token_version')
