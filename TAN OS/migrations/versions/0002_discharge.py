"""Record discharges and retryable roster cleanup."""
from alembic import op
import sqlalchemy as sa
revision = '0002_discharge'
down_revision = '0001_quotas'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('tanos_quota_discharge',
        sa.Column('person_id', sa.BigInteger, primary_key=True),
        sa.Column('username', sa.String(30), nullable=False),
        sa.Column('actor', sa.BigInteger, nullable=False),
        sa.Column('created', sa.String(40), nullable=False),
        sa.Column('finished', sa.Integer, nullable=False))

def downgrade():
    op.drop_table('tanos_quota_discharge')
