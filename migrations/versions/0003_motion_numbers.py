"""Stable motion numbers, including existing proposals."""

import sqlalchemy as sa
from alembic import context, op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.add_column("proposals", sa.Column("motion_number", sa.BigInteger(), nullable=True))
    op.create_table(
        "proposal_counters",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("value", sa.BigInteger(), nullable=False),
    )
    op.execute(
        "WITH numbered AS (SELECT id, row_number() OVER (ORDER BY created_at, id) AS number FROM proposals) UPDATE proposals SET motion_number = numbered.number FROM numbered WHERE proposals.id = numbered.id"
    )
    op.create_unique_constraint("uq_proposals_motion_number", "proposals", ["motion_number"])
    op.execute(
        "INSERT INTO proposal_counters (name, value) SELECT 'motion', COALESCE(MAX(motion_number), 0) FROM proposals"
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_constraint("uq_proposals_motion_number", "proposals", type_="unique")
        op.drop_column("proposals", "motion_number")
        op.drop_table("proposal_counters")
