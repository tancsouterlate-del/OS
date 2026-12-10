"""Explicit types, submitted-role snapshots and attachment links."""

import sqlalchemy as sa
from alembic import context, op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.add_column(
        "proposals",
        sa.Column("proposal_type", sa.String(32), nullable=False, server_default="motion"),
    )
    op.add_column(
        "proposals", sa.Column("role_ids", sa.JSON(), nullable=False, server_default="[]")
    )
    op.add_column(
        "proposals", sa.Column("attachment_links", sa.JSON(), nullable=False, server_default="[]")
    )
    op.drop_constraint("uq_proposals_motion_number", "proposals", type_="unique")
    op.create_unique_constraint(
        "uq_proposals_type_number", "proposals", ["proposal_type", "motion_number"]
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        # Different types can share numbers; silently merging would corrupt visible IDs.
        raise RuntimeError(
            "Downgrade requires an explicit plan for type-specific IDs and stored roles/links"
        )
