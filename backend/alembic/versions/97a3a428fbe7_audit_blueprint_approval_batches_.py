"""audit: blueprint approval, batches, question tracking, evaluation integrity

Revision ID: 97a3a428fbe7
Revises: bc968fe7f4a6
Create Date: 2026-12-20 09:22:05.277449
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '97a3a428fbe7'
down_revision: Union[str, None] = 'bc968fe7f4a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('candidate_batches',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('interview_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('source', sa.String(length=30), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['interview_id'], ['interviews.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_candidate_batches_interview_id'), 'candidate_batches', ['interview_id'], unique=False)
    op.add_column('candidates', sa.Column('batch_id', sa.UUID(), nullable=True))
    op.add_column('candidates', sa.Column('profile_verified_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('candidates', sa.Column('proctoring_accommodation', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('candidates', sa.Column('accommodation_notes', sa.Text(), nullable=True))
    op.drop_constraint('candidates_access_token_hash_key', 'candidates', type_='unique')
    op.create_index(op.f('ix_candidates_batch_id'), 'candidates', ['batch_id'], unique=False)
    op.create_foreign_key('fk_candidates_batch_id', 'candidates', 'candidate_batches', ['batch_id'], ['id'])
    op.drop_column('candidates', 'access_token_hash')
    op.add_column('conversations', sa.Column('paused_reason', sa.String(length=100), nullable=True))
    op.add_column('conversations', sa.Column('current_question_index', sa.Integer(), server_default='0', nullable=False))
    op.add_column('conversations', sa.Column('current_followups', sa.Integer(), server_default='0', nullable=False))
    op.add_column('conversations', sa.Column('question_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('conversations', sa.Column('coverage', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))
    op.add_column('evaluation_evidence', sa.Column('status', sa.String(length=20), server_default='assessed', nullable=False))
    op.alter_column('evaluation_evidence', 'score',
               existing_type=sa.INTEGER(),
               nullable=True)
    # Placeholder scores from "insufficient data" evaluations were never real assessments.
    op.execute(
        "UPDATE evaluation_evidence SET score = NULL, status = 'not_assessed' "
        "WHERE evaluation_id IN (SELECT id FROM evaluations WHERE model_name = 'insufficient_data')"
    )
    op.execute("UPDATE evaluations SET overall_score = NULL WHERE model_name = 'insufficient_data'")
    op.add_column('evaluations', sa.Column('coverage', sa.Float(), nullable=True))
    op.add_column('evaluations', sa.Column('summary', sa.Text(), nullable=True))
    op.add_column('interviews', sa.Column('uses_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('interviews', sa.Column('blueprint_status', sa.String(length=20), server_default='draft', nullable=False))
    op.add_column('interviews', sa.Column('blueprint_approved_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('interviews', sa.Column('blueprint_approved_by', sa.UUID(), nullable=True))
    op.add_column('interviews', sa.Column('proctoring_mode', sa.String(length=20), server_default='standard', nullable=False))
    op.create_foreign_key('fk_interviews_blueprint_approved_by', 'interviews', 'users', ['blueprint_approved_by'], ['id'])
    op.add_column('messages', sa.Column('kind', sa.String(length=20), nullable=True))
    op.add_column('messages', sa.Column('competency', sa.String(length=100), nullable=True))
    op.add_column('messages', sa.Column('question_index', sa.Integer(), nullable=True))
    op.execute("UPDATE messages SET turn_id = gen_random_uuid() WHERE turn_id IS NULL")
    op.alter_column('messages', 'turn_id',
               existing_type=sa.UUID(),
               nullable=False)
    op.create_unique_constraint('uq_conversation_turn', 'messages', ['conversation_id', 'turn_id'])
    op.add_column('recruiter_reviews', sa.Column('decision', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('recruiter_reviews', 'decision')
    op.drop_constraint('uq_conversation_turn', 'messages', type_='unique')
    op.alter_column('messages', 'turn_id',
               existing_type=sa.UUID(),
               nullable=True)
    op.drop_column('messages', 'question_index')
    op.drop_column('messages', 'competency')
    op.drop_column('messages', 'kind')
    op.drop_constraint('fk_interviews_blueprint_approved_by', 'interviews', type_='foreignkey')
    op.drop_column('interviews', 'proctoring_mode')
    op.drop_column('interviews', 'blueprint_approved_by')
    op.drop_column('interviews', 'blueprint_approved_at')
    op.drop_column('interviews', 'blueprint_status')
    op.drop_column('interviews', 'uses_count')
    op.drop_column('evaluations', 'summary')
    op.drop_column('evaluations', 'coverage')
    # Lossy: NOT NULL cannot represent "not assessed"; 0 marks those rows.
    op.execute("UPDATE evaluation_evidence SET score = 0 WHERE score IS NULL")
    op.alter_column('evaluation_evidence', 'score',
               existing_type=sa.INTEGER(),
               nullable=False)
    op.drop_column('evaluation_evidence', 'status')
    op.drop_column('conversations', 'coverage')
    op.drop_column('conversations', 'question_started_at')
    op.drop_column('conversations', 'current_followups')
    op.drop_column('conversations', 'current_question_index')
    op.drop_column('conversations', 'paused_reason')
    op.add_column('candidates', sa.Column('access_token_hash', sa.VARCHAR(length=255), autoincrement=False, nullable=True))
    op.drop_constraint('fk_candidates_batch_id', 'candidates', type_='foreignkey')
    op.drop_index(op.f('ix_candidates_batch_id'), table_name='candidates')
    op.create_unique_constraint('candidates_access_token_hash_key', 'candidates', ['access_token_hash'])
    op.drop_column('candidates', 'accommodation_notes')
    op.drop_column('candidates', 'proctoring_accommodation')
    op.drop_column('candidates', 'profile_verified_at')
    op.drop_column('candidates', 'batch_id')
    op.drop_index(op.f('ix_candidate_batches_interview_id'), table_name='candidate_batches')
    op.drop_table('candidate_batches')
