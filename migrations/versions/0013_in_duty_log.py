"""Persist inactivity request duty-log delivery."""

import sqlalchemy as sa
from alembic import context, op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.add_column(
            "tanos_in_request",
            sa.Column("duty_message_id", sa.BigInteger(), nullable=False, server_default="-1"),
        )
        op.execute(
            "UPDATE tanos_in_request SET duty_message_id = 0 WHERE status IN ('pending', 'accepting')"
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_column("tanos_in_request", "duty_message_id")
