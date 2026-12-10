"""Primary approval outbox and independent ledger delivery receipts."""

import sqlalchemy as sa
from alembic import context, op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "ledger":
        op.create_table(
            "publication_deliveries",
            sa.Column(
                "publication_id",
                sa.Uuid(),
                sa.ForeignKey("publications.id", ondelete="RESTRICT"),
                primary_key=True,
            ),
            sa.Column("community_guild_id", sa.BigInteger(), nullable=False),
            sa.Column("community_channel_id", sa.BigInteger(), nullable=False),
            sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("message_id", sa.BigInteger(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
    else:
        op.create_table(
            "publication_requests",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "proposal_id",
                sa.Uuid(),
                sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("proposal_version", sa.Integer(), nullable=False),
            sa.Column(
                "transition_id",
                sa.Uuid(),
                sa.ForeignKey("transitions.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("approved_by", sa.BigInteger(), nullable=False),
            sa.Column("snapshot", sa.JSON(), nullable=False),
            sa.Column("community_guild_id", sa.BigInteger(), nullable=False),
            sa.Column("community_channel_id", sa.BigInteger(), nullable=False),
            sa.Column("state", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("message_id", sa.BigInteger(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint("proposal_id", "proposal_version"),
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "ledger":
        op.drop_table("publication_deliveries")
    else:
        op.drop_table("publication_requests")
