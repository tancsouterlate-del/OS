"""Persist absolute EXEMPT LOG targets for retry-safe IN approvals."""

import sqlalchemy as sa
from alembic import context, op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.add_column("tanos_in_request", sa.Column("exempt_log_targets", sa.JSON(), nullable=True))


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_column("tanos_in_request", "exempt_log_targets")
