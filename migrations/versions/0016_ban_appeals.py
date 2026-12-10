"""Persistent game and Discord ban appeal cases."""

import sqlalchemy as sa
from alembic import context, op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.create_table(
        "ban_appeals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("applicant_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("open_key", sa.String(100), nullable=True, unique=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("review_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("review_message_id", sa.BigInteger(), nullable=True),
        sa.Column("reviewer_id", sa.BigInteger(), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("receipts", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("delivered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("kind IN ('game','discord')"),
        sa.CheckConstraint("state IN ('pending','approved','denied')"),
    )
    op.create_index("ix_ban_appeals_applicant_id", "ban_appeals", ["applicant_id"])
    op.create_table(
        "appeal_counters",
        sa.Column("kind", sa.String(12), primary_key=True),
        sa.Column("value", sa.BigInteger(), nullable=False),
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_table("appeal_counters")
        op.drop_index("ix_ban_appeals_applicant_id", table_name="ban_appeals")
        op.drop_table("ban_appeals")
