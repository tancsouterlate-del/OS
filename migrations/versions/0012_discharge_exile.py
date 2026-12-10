"""Track new officer-confirmed exiles without exiling historical discharges."""

import sqlalchemy as sa
from alembic import context, op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.add_column(
            "tanos_quota_discharge",
            sa.Column("requires_exile", sa.Integer(), nullable=False, server_default="0"),
        )
        op.add_column(
            "tanos_quota_discharge",
            sa.Column("exile_state", sa.String(20), nullable=False, server_default="not_requested"),
        )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_column("tanos_quota_discharge", "exile_state")
        op.drop_column("tanos_quota_discharge", "requires_exile")
