"""Hiring campaigns: job/campaign fields, spreadsheet imports, resume attachments, recruiter decisions and notes,
campaign summary reports, HTML/idempotent emails, invitation tracking

Revision ID: d7f3a9c1e5b2
Revises: c41d7e2a9b10
Create Date: 2026-12-20 14:16:43.438341
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'd7f3a9c1e5b2'
down_revision: Union[str, None] = 'c41d7e2a9b10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('campaign_reports',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('interview_id', sa.UUID(), nullable=False),
    sa.Column('org_id', sa.UUID(), nullable=False),
    sa.Column('trigger', sa.String(length=20), nullable=False),
    sa.Column('requested_by', sa.UUID(), nullable=True),
    sa.Column('snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('email_ids', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['interview_id'], ['interviews.id'], ),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_campaign_reports_interview_id'), 'campaign_reports', ['interview_id'], unique=False)
    op.create_index('uq_campaign_auto_report', 'campaign_reports', ['interview_id'], unique=True, postgresql_where=sa.text("trigger <> 'manual'"))
    op.create_table('candidate_imports',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('org_id', sa.UUID(), nullable=False),
    sa.Column('interview_id', sa.UUID(), nullable=False),
    sa.Column('batch_id', sa.UUID(), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('file_type', sa.String(length=10), nullable=False),
    sa.Column('file_sha256', sa.String(length=64), nullable=False),
    sa.Column('file_bytes', sa.LargeBinary(), nullable=True),
    sa.Column('file_deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('sheet_name', sa.String(length=255), nullable=True),
    sa.Column('header_row', sa.Integer(), nullable=True),
    sa.Column('headers', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('detected_mapping', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('mapping', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('total_rows', sa.Integer(), server_default='0', nullable=False),
    sa.Column('counts', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('warnings', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rows_purged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['batch_id'], ['candidate_batches.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['interview_id'], ['interviews.id'], ),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_candidate_imports_interview_id'), 'candidate_imports', ['interview_id'], unique=False)
    op.create_index(op.f('ix_candidate_imports_org_id'), 'candidate_imports', ['org_id'], unique=False)
    op.create_index(op.f('ix_candidate_imports_status'), 'candidate_imports', ['status'], unique=False)
    op.create_table('candidate_decisions',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('candidate_id', sa.UUID(), nullable=False),
    sa.Column('decided_by', sa.UUID(), nullable=False),
    sa.Column('decision', sa.String(length=20), nullable=False),
    sa.Column('from_stage', sa.String(length=20), nullable=True),
    sa.Column('to_stage', sa.String(length=20), nullable=False),
    sa.Column('ai_recommendation', sa.String(length=30), nullable=True),
    sa.Column('overrides_ai', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id'], ),
    sa.ForeignKeyConstraint(['decided_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_candidate_decisions_candidate_id'), 'candidate_decisions', ['candidate_id'], unique=False)
    op.create_table('candidate_notes',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('candidate_id', sa.UUID(), nullable=False),
    sa.Column('author_id', sa.UUID(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['author_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_candidate_notes_candidate_id'), 'candidate_notes', ['candidate_id'], unique=False)
    op.create_table('import_attachments',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('import_id', sa.UUID(), nullable=False),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('filename_key', sa.String(length=255), nullable=False),
    sa.Column('file_type', sa.String(length=10), nullable=False),
    sa.Column('file_sha256', sa.String(length=64), nullable=False),
    sa.Column('file_bytes', sa.LargeBinary(), nullable=True),
    sa.Column('matched_row', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['import_id'], ['candidate_imports.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('import_id', 'filename_key', name='uq_import_attachment')
    )
    op.create_index(op.f('ix_import_attachments_import_id'), 'import_attachments', ['import_id'], unique=False)
    op.create_table('candidate_import_rows',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('import_id', sa.UUID(), nullable=False),
    sa.Column('row_number', sa.Integer(), nullable=False),
    sa.Column('values', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('errors', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('warnings', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('duplicate_of', sa.String(length=120), nullable=True),
    sa.Column('resume_ref', sa.String(length=500), nullable=True),
    sa.Column('resume_upload_id', sa.UUID(), nullable=True),
    sa.Column('candidate_id', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id'], ),
    sa.ForeignKeyConstraint(['import_id'], ['candidate_imports.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['resume_upload_id'], ['resume_uploads.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('import_id', 'row_number', name='uq_import_row')
    )
    op.create_index(op.f('ix_candidate_import_rows_import_id'), 'candidate_import_rows', ['import_id'], unique=False)
    op.create_index(op.f('ix_candidate_import_rows_status'), 'candidate_import_rows', ['status'], unique=False)
    op.add_column('candidates', sa.Column('phone', sa.String(length=40), nullable=True))
    op.add_column('candidates', sa.Column('college', sa.String(length=255), nullable=True))
    op.add_column('candidates', sa.Column('experience_label', sa.String(length=100), nullable=True))
    op.add_column('candidates', sa.Column('experience_years', sa.Float(), nullable=True))
    op.add_column('candidates', sa.Column('source', sa.String(length=20), server_default='manual', nullable=False))
    op.add_column('candidates', sa.Column('import_id', sa.UUID(), nullable=True))
    op.add_column('candidates', sa.Column('link_opened_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('candidates', sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_candidates_import_id'), 'candidates', ['import_id'], unique=False)
    op.create_foreign_key('fk_candidates_import', 'candidates', 'candidate_imports', ['import_id'], ['id'], use_alter=True)
    op.add_column('email_messages', sa.Column('body_html', sa.Text(), nullable=True))
    op.add_column('email_messages', sa.Column('interview_id', sa.UUID(), nullable=True))
    op.add_column('email_messages', sa.Column('idempotency_key', sa.String(length=120), nullable=True))
    op.create_index(op.f('ix_email_messages_interview_id'), 'email_messages', ['interview_id'], unique=False)
    op.create_unique_constraint('uq_email_messages_idempotency_key', 'email_messages', ['idempotency_key'])
    op.create_foreign_key('fk_email_messages_interview', 'email_messages', 'interviews', ['interview_id'], ['id'])
    op.add_column('interviews', sa.Column('department', sa.String(length=255), nullable=True))
    op.add_column('interviews', sa.Column('location', sa.String(length=255), nullable=True))
    op.add_column('interviews', sa.Column('max_years_experience', sa.Integer(), nullable=True))
    op.add_column('interviews', sa.Column('interview_language', sa.String(length=20), server_default='en-IN', nullable=False))
    op.add_column('interviews', sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('interviews', sa.Column('invite_ttl_days', sa.Integer(), nullable=True))
    op.add_column('interviews', sa.Column('support_email', sa.String(length=255), nullable=True))
    op.add_column('interviews', sa.Column('job_analysis', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))
    op.add_column('interviews', sa.Column('campaign_status', sa.String(length=20), server_default='draft', nullable=False))
    op.add_column('interviews', sa.Column('launched_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('interviews', sa.Column('launched_by', sa.UUID(), nullable=True))
    op.add_column('interviews', sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('interviews', sa.Column('report_recipients', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.create_foreign_key('fk_interviews_launched_by', 'interviews', 'users', ['launched_by'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_interviews_launched_by', 'interviews', type_='foreignkey')
    op.drop_column('interviews', 'report_recipients')
    op.drop_column('interviews', 'closed_at')
    op.drop_column('interviews', 'launched_by')
    op.drop_column('interviews', 'launched_at')
    op.drop_column('interviews', 'campaign_status')
    op.drop_column('interviews', 'job_analysis')
    op.drop_column('interviews', 'support_email')
    op.drop_column('interviews', 'invite_ttl_days')
    op.drop_column('interviews', 'deadline_at')
    op.drop_column('interviews', 'interview_language')
    op.drop_column('interviews', 'max_years_experience')
    op.drop_column('interviews', 'location')
    op.drop_column('interviews', 'department')
    op.drop_constraint('fk_email_messages_interview', 'email_messages', type_='foreignkey')
    op.drop_constraint('uq_email_messages_idempotency_key', 'email_messages', type_='unique')
    op.drop_index(op.f('ix_email_messages_interview_id'), table_name='email_messages')
    op.drop_column('email_messages', 'idempotency_key')
    op.drop_column('email_messages', 'interview_id')
    op.drop_column('email_messages', 'body_html')
    op.drop_constraint('fk_candidates_import', 'candidates', type_='foreignkey')
    op.drop_index(op.f('ix_candidates_import_id'), table_name='candidates')
    op.drop_column('candidates', 'expired_at')
    op.drop_column('candidates', 'link_opened_at')
    op.drop_column('candidates', 'import_id')
    op.drop_column('candidates', 'source')
    op.drop_column('candidates', 'experience_years')
    op.drop_column('candidates', 'experience_label')
    op.drop_column('candidates', 'college')
    op.drop_column('candidates', 'phone')
    op.drop_index(op.f('ix_candidate_import_rows_status'), table_name='candidate_import_rows')
    op.drop_index(op.f('ix_candidate_import_rows_import_id'), table_name='candidate_import_rows')
    op.drop_table('candidate_import_rows')
    op.drop_index(op.f('ix_import_attachments_import_id'), table_name='import_attachments')
    op.drop_table('import_attachments')
    op.drop_index(op.f('ix_candidate_notes_candidate_id'), table_name='candidate_notes')
    op.drop_table('candidate_notes')
    op.drop_index(op.f('ix_candidate_decisions_candidate_id'), table_name='candidate_decisions')
    op.drop_table('candidate_decisions')
    op.drop_index(op.f('ix_candidate_imports_status'), table_name='candidate_imports')
    op.drop_index(op.f('ix_candidate_imports_org_id'), table_name='candidate_imports')
    op.drop_index(op.f('ix_candidate_imports_interview_id'), table_name='candidate_imports')
    op.drop_table('candidate_imports')
    op.drop_index('uq_campaign_auto_report', table_name='campaign_reports', postgresql_where=sa.text("trigger <> 'manual'"))
    op.drop_index(op.f('ix_campaign_reports_interview_id'), table_name='campaign_reports')
    op.drop_table('campaign_reports')
