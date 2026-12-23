"""experiment jobs: cost gate, attempts, shared replays, run linkage on tutor_runs

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

JOB = "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', 'PARTIALLY_COMPLETED')"


def upgrade() -> None:
    for name, col in [
        ("cost_estimate", postgresql.JSONB()), ("cost_estimate_sha256", sa.String(64)),
        ("budget_usd", sa.Numeric(14, 6)), ("confirmed_estimate_sha256", sa.String(64)),
        ("confirmed_at", sa.DateTime(timezone=True)), ("confirmation_note", sa.Text()), ("stop_reason", sa.Text()),
    ]:
        op.add_column("experiment_runs", sa.Column(name, col, nullable=True))
    op.add_column("experiment_responses", sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("experiment_responses", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tutor_runs", sa.Column("experiment_run_id", sa.UUID(), nullable=True))
    op.create_foreign_key(op.f("fk_tutor_runs_experiment_run_id_experiment_runs"), "tutor_runs", "experiment_runs",
                          ["experiment_run_id"], ["id"])
    op.create_index(op.f("ix_tutor_runs_experiment_run_id"), "tutor_runs", ["experiment_run_id"])
    op.create_table(
        "experiment_replays",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("scenario_pk", sa.UUID(), nullable=False),
        sa.Column("repetition", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("trace", postgresql.JSONB(), nullable=True),
        sa.Column("final_query", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(JOB, name=op.f("ck_experiment_replays_status")),
        sa.ForeignKeyConstraint(["run_id"], ["experiment_runs.id"], name=op.f("fk_experiment_replays_run_id_experiment_runs")),
        sa.ForeignKeyConstraint(["scenario_pk"], ["scenarios.id"], name=op.f("fk_experiment_replays_scenario_pk_scenarios")),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"], name=op.f("fk_experiment_replays_student_id_students")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment_replays")),
        sa.UniqueConstraint("run_id", "scenario_pk", "repetition",
                            name=op.f("uq_experiment_replays_run_id_scenario_pk_repetition")),
    )


def downgrade() -> None:
    op.drop_table("experiment_replays")
    op.drop_index(op.f("ix_tutor_runs_experiment_run_id"), table_name="tutor_runs")
    op.drop_constraint(op.f("fk_tutor_runs_experiment_run_id_experiment_runs"), "tutor_runs", type_="foreignkey")
    op.drop_column("tutor_runs", "experiment_run_id")
    op.drop_column("experiment_responses", "finished_at")
    op.drop_column("experiment_responses", "attempts")
    for name in ("stop_reason", "confirmation_note", "confirmed_at", "confirmed_estimate_sha256", "budget_usd",
                 "cost_estimate_sha256", "cost_estimate"):
        op.drop_column("experiment_runs", name)
