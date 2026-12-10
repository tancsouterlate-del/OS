"""Durable community history scan cursors and trusted Dyno punishment metadata."""

import sqlalchemy as sa
from alembic import context, op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.add_column(
        "message_tracking_scopes",
        sa.Column("inventory_complete", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "community_history_cursors",
        sa.Column("channel_id", sa.BigInteger(), primary_key=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("before_id", sa.BigInteger(), nullable=False),
        sa.Column("latest_id", sa.BigInteger(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(40), nullable=False),
    )
    op.create_index(
        "ix_community_history_cursors_guild_id", "community_history_cursors", ["guild_id"]
    )
    op.create_table(
        "dyno_moderation_records",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("record_key", sa.String(100), primary_key=True),
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("source_message_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_dyno_records_target", "dyno_moderation_records", ["guild_id", "target_id", "kind"]
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        op.drop_index("ix_dyno_records_target", table_name="dyno_moderation_records")
        op.drop_table("dyno_moderation_records")
        op.drop_index(
            "ix_community_history_cursors_guild_id", table_name="community_history_cursors"
        )
        op.drop_table("community_history_cursors")
        op.drop_column("message_tracking_scopes", "inventory_complete")
