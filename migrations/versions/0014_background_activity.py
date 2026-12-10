"""Record observed community message metadata for private background checks."""

import sqlalchemy as sa
from alembic import context, op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.create_table(
        "message_tracking_scopes",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "observed_messages",
        sa.Column("message_id", sa.BigInteger(), primary_key=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_observed_messages_guild_author", "observed_messages", ["guild_id", "author_id"]
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_index("ix_observed_messages_guild_author", table_name="observed_messages")
        op.drop_table("observed_messages")
        op.drop_table("message_tracking_scopes")
