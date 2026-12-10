BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE TABLE proposals (
    id UUID NOT NULL, 
    guild_id BIGINT NOT NULL, 
    area VARCHAR(32) NOT NULL, 
    author_id BIGINT NOT NULL, 
    title VARCHAR(200) NOT NULL, 
    body TEXT NOT NULL, 
    status VARCHAR(16) DEFAULT 'draft' NOT NULL, 
    version INTEGER DEFAULT '1' NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    CHECK (status IN ('draft','submitted','passed','failed','vetoed')), 
    CHECK (length(title) BETWEEN 1 AND 200), 
    CHECK (length(body) BETWEEN 1 AND 4000)
);

CREATE TABLE votes (
    id UUID NOT NULL, 
    proposal_id UUID NOT NULL, 
    voter_id BIGINT NOT NULL, 
    choice VARCHAR(8) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (proposal_id, voter_id), 
    CHECK (choice IN ('yes','no','abstain')), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT
);

CREATE TABLE audit_events (
    id UUID NOT NULL, 
    actor_id BIGINT NOT NULL, 
    proposal_id UUID NOT NULL, 
    action VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT
);

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

-- Running upgrade 0001 -> 0002

CREATE TABLE proposal_posts (
    proposal_id UUID NOT NULL, 
    request_id BIGINT NOT NULL, 
    channel_id BIGINT NOT NULL, 
    message_id BIGINT, 
    state VARCHAR(16) DEFAULT 'pending' NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (proposal_id), 
    CHECK (state IN ('pending','sending','posted','uncertain')), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT, 
    UNIQUE (request_id)
);

UPDATE alembic_version SET version_num='0002' WHERE alembic_version.version_num = '0001';

-- Running upgrade 0002 -> 0003

ALTER TABLE proposals ADD COLUMN motion_number BIGINT;

CREATE TABLE proposal_counters (
    name VARCHAR(32) NOT NULL, 
    value BIGINT NOT NULL, 
    PRIMARY KEY (name)
);

WITH numbered AS (SELECT id, row_number() OVER (ORDER BY created_at, id) AS number FROM proposals) UPDATE proposals SET motion_number = numbered.number FROM numbered WHERE proposals.id = numbered.id;

ALTER TABLE proposals ADD CONSTRAINT uq_proposals_motion_number UNIQUE (motion_number);

INSERT INTO proposal_counters (name, value) SELECT 'motion', COALESCE(MAX(motion_number), 0) FROM proposals;

UPDATE alembic_version SET version_num='0003' WHERE alembic_version.version_num = '0002';

-- Running upgrade 0003 -> 0004

ALTER TABLE proposals ADD COLUMN proposal_type VARCHAR(32) DEFAULT 'motion' NOT NULL;

ALTER TABLE proposals ADD COLUMN role_ids JSON DEFAULT '[]' NOT NULL;

ALTER TABLE proposals ADD COLUMN attachment_links JSON DEFAULT '[]' NOT NULL;

ALTER TABLE proposals DROP CONSTRAINT uq_proposals_motion_number;

ALTER TABLE proposals ADD CONSTRAINT uq_proposals_type_number UNIQUE (proposal_type, motion_number);

UPDATE alembic_version SET version_num='0004' WHERE alembic_version.version_num = '0003';

-- Running upgrade 0004 -> 0005

CREATE TABLE ballots (
    proposal_id UUID NOT NULL, 
    required_ids JSON DEFAULT '[]' NOT NULL, 
    approve_count INTEGER DEFAULT '0' NOT NULL, 
    reject_count INTEGER DEFAULT '0' NOT NULL, 
    version INTEGER DEFAULT '1' NOT NULL, 
    displayed_version INTEGER DEFAULT '0' NOT NULL, 
    checked_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    closed_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (proposal_id), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT
);

UPDATE alembic_version SET version_num='0005' WHERE alembic_version.version_num = '0004';

-- Running upgrade 0005 -> 0006

ALTER TABLE proposals ADD COLUMN origin_area VARCHAR(32);

UPDATE proposals SET origin_area = area;

ALTER TABLE votes ADD COLUMN stage VARCHAR(32) DEFAULT 'initial' NOT NULL;

UPDATE votes SET stage = 'main_boa' FROM proposals WHERE votes.proposal_id = proposals.id AND proposals.area = 'main_boa';

ALTER TABLE votes DROP CONSTRAINT votes_proposal_id_voter_id_key;

ALTER TABLE votes ADD CONSTRAINT uq_votes_stage_voter UNIQUE (proposal_id, stage, voter_id);

CREATE TABLE transitions (
    id UUID NOT NULL, 
    proposal_id UUID NOT NULL, 
    area VARCHAR(32) NOT NULL, 
    snapshot JSON NOT NULL, 
    source_channel_id BIGINT NOT NULL, 
    source_message_id BIGINT NOT NULL, 
    storage_channel_id BIGINT NOT NULL, 
    storage_message_id BIGINT, 
    storage_state VARCHAR(16) DEFAULT 'pending' NOT NULL, 
    next_channel_id BIGINT, 
    next_message_id BIGINT, 
    next_state VARCHAR(16) DEFAULT 'skipped' NOT NULL, 
    activated BOOLEAN DEFAULT false NOT NULL, 
    deleted BOOLEAN DEFAULT false NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (proposal_id, area), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT
);

UPDATE alembic_version SET version_num='0006' WHERE alembic_version.version_num = '0005';

-- Running upgrade 0006 -> 0007

CREATE TABLE publication_requests (
    id UUID NOT NULL, 
    proposal_id UUID NOT NULL, 
    proposal_version INTEGER NOT NULL, 
    transition_id UUID NOT NULL, 
    approved_by BIGINT NOT NULL, 
    snapshot JSON NOT NULL, 
    community_guild_id BIGINT NOT NULL, 
    community_channel_id BIGINT NOT NULL, 
    state VARCHAR(24) DEFAULT 'pending' NOT NULL, 
    message_id BIGINT, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (proposal_id, proposal_version), 
    FOREIGN KEY(proposal_id) REFERENCES proposals (id) ON DELETE RESTRICT, 
    FOREIGN KEY(transition_id) REFERENCES transitions (id) ON DELETE RESTRICT
);

UPDATE alembic_version SET version_num='0007' WHERE alembic_version.version_num = '0006';

-- Running upgrade 0007 -> 0008

CREATE TABLE suggestions (
    message_id BIGSERIAL NOT NULL, 
    snapshot JSON NOT NULL, 
    state VARCHAR(32) DEFAULT 'collecting' NOT NULL, 
    review_message_id BIGINT, 
    response TEXT, 
    reviewer_id BIGINT, 
    featured_message_id BIGINT, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (message_id)
);

UPDATE alembic_version SET version_num='0008' WHERE alembic_version.version_num = '0007';

-- Running upgrade 0008 -> 0009

CREATE TABLE promotion_applications (
    id UUID NOT NULL, 
    user_id BIGINT NOT NULL, 
    snapshot JSON NOT NULL, 
    state VARCHAR(32) DEFAULT 'pending' NOT NULL, 
    receipts JSON DEFAULT '{}' NOT NULL, 
    reviewer_id BIGINT, 
    feedback TEXT, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_promotion_applications_user_id ON promotion_applications (user_id);

UPDATE alembic_version SET version_num='0009' WHERE alembic_version.version_num = '0008';

COMMIT;

