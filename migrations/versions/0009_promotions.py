"""Roblox promotion application state and step receipts; no ledger changes."""

import sqlalchemy as sa
from alembic import context, op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.create_table(
            "promotion_applications",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("snapshot", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(32), nullable=False, server_default="pending"),
            sa.Column("receipts", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("reviewer_id", sa.BigInteger()),
            sa.Column("feedback", sa.Text()),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index("ix_promotion_applications_user_id", "promotion_applications", ["user_id"])


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_table("promotion_applications")
