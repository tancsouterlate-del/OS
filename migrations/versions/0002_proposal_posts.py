"""Durable proposal posting receipts; ledger schema unchanged."""

import sqlalchemy as sa
from alembic import context, op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.create_table(
            "proposal_posts",
            sa.Column(
                "proposal_id",
                sa.Uuid(),
                sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
                primary_key=True,
            ),
            sa.Column("request_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("channel_id", sa.BigInteger(), nullable=False),
            sa.Column("message_id", sa.BigInteger(), nullable=True),
            sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint("state IN ('pending','sending','posted','uncertain')"),
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_table("proposal_posts")
