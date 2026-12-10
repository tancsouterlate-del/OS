"""Initial isolated primary and ledger schemas.

Frozen schema definitions: do not import application models into revisions.
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def timestamp():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "ledger":
        op.create_table(
            "publications",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("proposal_id", sa.Uuid(), nullable=False),
            sa.Column("proposal_version", sa.Integer(), nullable=False),
            sa.Column("guild_id", sa.BigInteger(), nullable=False),
            sa.Column("approved_by", sa.BigInteger(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            timestamp(),
            sa.UniqueConstraint("proposal_id", "proposal_version"),
            sa.CheckConstraint("length(content_sha256) = 64"),
        )
        return
    op.create_table(
        "proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("area", sa.String(32), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        timestamp(),
        sa.CheckConstraint("status IN ('draft','submitted','passed','failed','vetoed')"),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200"),
        sa.CheckConstraint("length(body) BETWEEN 1 AND 4000"),
    )
    op.create_table(
        "votes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.Uuid(),
            sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("voter_id", sa.BigInteger(), nullable=False),
        sa.Column("choice", sa.String(8), nullable=False),
        timestamp(),
        sa.UniqueConstraint("proposal_id", "voter_id"),
        sa.CheckConstraint("choice IN ('yes','no','abstain')"),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "proposal_id",
            sa.Uuid(),
            sa.ForeignKey("proposals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("action", sa.String(64), nullable=False),
        timestamp(),
    )


def downgrade():
    if context.get_x_argument(as_dictionary=True)["database"] == "ledger":
        op.drop_table("publications")
    else:
        for table in ("audit_events", "votes", "proposals"):
            op.drop_table(table)
