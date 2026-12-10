"""Stage-specific votes and durable archive/forward/delete receipts."""

import sqlalchemy as sa
from alembic import context, op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.add_column("proposals", sa.Column("origin_area", sa.String(32), nullable=True))
    op.execute("UPDATE proposals SET origin_area = area")
    op.add_column(
        "votes", sa.Column("stage", sa.String(32), nullable=False, server_default="initial")
    )
    op.execute(
        "UPDATE votes SET stage = 'main_boa' FROM proposals WHERE votes.proposal_id = proposals.id AND proposals.area = 'main_boa'"
    )
    op.drop_constraint("votes_proposal_id_voter_id_key", "votes", type_="unique")
    op.create_unique_constraint(
        "uq_votes_stage_voter", "votes", ["proposal_id", "stage", "voter_id"]
    )
    op.create_table(
        "transitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.Uuid(),
            sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("area", sa.String(32), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("source_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("source_message_id", sa.BigInteger(), nullable=False),
        sa.Column("storage_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("storage_message_id", sa.BigInteger(), nullable=True),
        sa.Column("storage_state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("next_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("next_message_id", sa.BigInteger(), nullable=True),
        sa.Column("next_state", sa.String(16), nullable=False, server_default="skipped"),
        sa.Column("activated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("proposal_id", "area"),
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        raise RuntimeError(
            "Transition history and stage-specific votes require a verified downgrade plan"
        )
