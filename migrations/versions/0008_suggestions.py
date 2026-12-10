"""Independent suggestion review and delivery tracking in primary only."""

import sqlalchemy as sa
from alembic import context, op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.create_table(
            "suggestions",
            sa.Column("message_id", sa.BigInteger(), primary_key=True),
            sa.Column("snapshot", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(32), nullable=False, server_default="collecting"),
            sa.Column("review_message_id", sa.BigInteger()),
            sa.Column("response", sa.Text()),
            sa.Column("reviewer_id", sa.BigInteger()),
            sa.Column("featured_message_id", sa.BigInteger()),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_table("suggestions")
