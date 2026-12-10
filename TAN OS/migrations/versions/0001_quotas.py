"""Create isolated quota tables; existing application tables are untouched."""
from alembic import op
import sqlalchemy as sa
revision = '0001_quotas'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('tanos_quota_state', sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('period', sa.Integer, nullable=False), sa.Column('started', sa.String(40), nullable=False),
        sa.Column('initialized', sa.Integer, nullable=False), sa.Column('shift_cursor', sa.BigInteger, nullable=False),
        sa.Column('event_cursor', sa.BigInteger, nullable=False))
    op.create_table('tanos_quota_person', sa.Column('id', sa.BigInteger, primary_key=True),
        sa.Column('username', sa.String(30), nullable=False),
        *[sa.Column(k, sa.BigInteger, nullable=False) for k in ('weekly', 'lifetime')],
        *[sa.Column(k, sa.Integer, nullable=False) for k in ('orientation', 'trainings', 'onsite', 'attempts', 'lifetime_half')])
    op.create_table('tanos_quota_log', sa.Column('message_id', sa.BigInteger, primary_key=True),
        sa.Column('person_id', sa.BigInteger, nullable=False), sa.Column('period', sa.Integer, nullable=False),
        sa.Column('kind', sa.String(30), nullable=False), sa.Column('amount', sa.BigInteger, nullable=False),
        sa.Column('approver', sa.BigInteger, nullable=False), sa.Column('source', sa.Text, nullable=False))
    op.create_table('tanos_quota_archive', sa.Column('period', sa.Integer, primary_key=True),
        sa.Column('person_id', sa.BigInteger, primary_key=True), sa.Column('weekly', sa.BigInteger, nullable=False),
        sa.Column('points_half', sa.Integer, nullable=False), sa.Column('categories', sa.String(200), nullable=False),
        sa.Column('reset_by', sa.BigInteger, nullable=False), sa.Column('closed', sa.String(40), nullable=False))

def downgrade():
    for name in ('tanos_quota_archive', 'tanos_quota_log', 'tanos_quota_person', 'tanos_quota_state'):
        op.drop_table(name)
