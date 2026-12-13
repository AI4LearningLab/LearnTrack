"""Add deployment-only tester invitations and durable usage accounting."""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("is_tester", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("pilot_notice_acknowledged_at", sa.DateTime(timezone=True)))
    op.create_table("pilot_invites",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("claimed_by", sa.UUID(), sa.ForeignKey("users.id"), unique=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_table("pilot_requests",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.UUID(), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("retries", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("session_id", "request_id"))
    op.create_index("ix_pilot_requests_user_id", "pilot_requests", ["user_id"])
    op.create_table("pilot_usage_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("request_id", sa.UUID(), sa.ForeignKey("pilot_requests.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_pilot_usage_events_created_at", "pilot_usage_events", ["created_at"])


def downgrade():
    op.drop_table("pilot_usage_events")
    op.drop_table("pilot_requests")
    op.drop_table("pilot_invites")
    op.drop_column("users", "pilot_notice_acknowledged_at")
    op.drop_column("users", "is_tester")
