"""Add live-only turn journal. Existing data and research tables are unchanged."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "product_turn_traces",
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("events", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("message_id", name=op.f("pk_product_turn_traces")),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], name=op.f("fk_product_turn_traces_message_id_messages")),
    )


def downgrade():
    op.drop_table("product_turn_traces")
