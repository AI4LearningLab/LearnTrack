"""Product execution queue, distinct from frozen experimental tables.
Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
revision='0004'
down_revision='0003'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('product_jobs',sa.Column('run_id',sa.UUID(),nullable=False),sa.Column('status',sa.String(16),nullable=False),sa.Column('error',sa.Text()),sa.Column('requested_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),sa.PrimaryKeyConstraint('run_id',name=op.f('pk_product_jobs')),sa.ForeignKeyConstraint(['run_id'],['experiment_runs.id'],name=op.f('fk_product_jobs_run_id_experiment_runs')),sa.CheckConstraint("status IN ('QUEUED','RUNNING','DONE','FAILED','CANCELLED','CANCEL_REQUESTED')",name=op.f('ck_product_jobs_status')))

def downgrade():
    op.drop_table('product_jobs')
