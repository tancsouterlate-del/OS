"""Durable IN submissions, decisions, notifications and cleanup state."""
from alembic import op
import sqlalchemy as sa
revision='0003_in_requests'
down_revision='0002_discharge'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('tanos_in_request',
        sa.Column('id',sa.String(36),primary_key=True),
        *[sa.Column(k,sa.BigInteger,nullable=False) for k in ('discord_id','person_id','message_id','channel_id','reviewer')],
        sa.Column('username',sa.String(30),nullable=False),sa.Column('until',sa.String(10),nullable=False),
        sa.Column('reason',sa.Text,nullable=False),sa.Column('status',sa.String(20),nullable=False),
        sa.Column('created',sa.String(40),nullable=False),
        sa.Column('notified',sa.Integer,nullable=False),sa.Column('cleaned',sa.Integer,nullable=False))

def downgrade():op.drop_table('tanos_in_request')
