"""Security Corps quota and IN-request tables in the primary database only."""

import sqlalchemy as sa
from alembic import context, op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] != "primary":
        return
    op.create_table(
        "tanos_quota_state",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("period", sa.Integer, nullable=False),
        sa.Column("started", sa.String(40), nullable=False),
        sa.Column("initialized", sa.Integer, nullable=False),
        sa.Column("shift_cursor", sa.BigInteger, nullable=False),
        sa.Column("event_cursor", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "tanos_quota_person",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("username", sa.String(30), nullable=False),
        *[sa.Column(k, sa.BigInteger, nullable=False) for k in ("weekly", "lifetime")],
        *[
            sa.Column(k, sa.Integer, nullable=False)
            for k in ("orientation", "trainings", "onsite", "attempts", "lifetime_half")
        ],
    )
    op.create_table(
        "tanos_quota_log",
        sa.Column("message_id", sa.BigInteger, primary_key=True),
        sa.Column("person_id", sa.BigInteger, nullable=False),
        sa.Column("period", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("approver", sa.BigInteger, nullable=False),
        sa.Column("source", sa.Text, nullable=False),
    )
    op.create_table(
        "tanos_quota_archive",
        sa.Column("period", sa.Integer, primary_key=True),
        sa.Column("person_id", sa.BigInteger, primary_key=True),
        sa.Column("weekly", sa.BigInteger, nullable=False),
        sa.Column("points_half", sa.Integer, nullable=False),
        sa.Column("categories", sa.String(200), nullable=False),
        sa.Column("reset_by", sa.BigInteger, nullable=False),
        sa.Column("closed", sa.String(40), nullable=False),
    )
    op.create_table(
        "tanos_quota_discharge",
        sa.Column("person_id", sa.BigInteger, primary_key=True),
        sa.Column("username", sa.String(30), nullable=False),
        sa.Column("actor", sa.BigInteger, nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("finished", sa.Integer, nullable=False),
    )
    op.create_table(
        "tanos_in_request",
        sa.Column("id", sa.String(36), primary_key=True),
        *[
            sa.Column(k, sa.BigInteger, nullable=False)
            for k in ("discord_id", "person_id", "message_id", "channel_id", "reviewer")
        ],
        sa.Column("username", sa.String(30), nullable=False),
        sa.Column("until", sa.String(10), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("notified", sa.Integer, nullable=False),
        sa.Column("cleaned", sa.Integer, nullable=False),
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "primary":
        for name in (
            "tanos_in_request",
            "tanos_quota_discharge",
            "tanos_quota_archive",
            "tanos_quota_log",
            "tanos_quota_person",
            "tanos_quota_state",
        ):
            op.drop_table(name)
