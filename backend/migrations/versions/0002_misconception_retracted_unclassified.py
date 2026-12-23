"""misconception RETRACTED status; unclassified records may lack a concept

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

OLD = "status IN ('CANDIDATE', 'ACTIVE', 'RESOLVED', 'UNCLASSIFIED_PENDING_REVIEW')"
NEW = "status IN ('CANDIDATE', 'ACTIVE', 'RESOLVED', 'RETRACTED', 'UNCLASSIFIED_PENDING_REVIEW')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_learner_misconceptions_status"), "learner_misconceptions", type_="check")
    op.create_check_constraint("status", "learner_misconceptions", NEW)
    op.alter_column("learner_misconceptions", "concept_id", existing_type=sa.String(64), nullable=True)
    op.create_check_constraint("classified_has_concept", "learner_misconceptions",
                               "misconception_id IS NULL OR concept_id IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_learner_misconceptions_classified_has_concept"), "learner_misconceptions", type_="check")
    op.execute("DELETE FROM misconception_history WHERE learner_misconception_id IN "
               "(SELECT id FROM learner_misconceptions WHERE concept_id IS NULL OR status = 'RETRACTED')")
    op.execute("DELETE FROM learner_misconceptions WHERE concept_id IS NULL OR status = 'RETRACTED'")
    op.alter_column("learner_misconceptions", "concept_id", existing_type=sa.String(64), nullable=False)
    op.drop_constraint(op.f("ck_learner_misconceptions_status"), "learner_misconceptions", type_="check")
    op.create_check_constraint("status", "learner_misconceptions", OLD)
