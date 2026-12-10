"""Dynamic voting roster and durable display reconciliation."""

import sqlalchemy as sa
from alembic import context, op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.create_table(
            "ballots",
            sa.Column(
                "proposal_id",
                sa.Uuid(),
                sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
                primary_key=True,
            ),
            sa.Column("required_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("approve_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("reject_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("displayed_version", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "checked_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_table("ballots")
