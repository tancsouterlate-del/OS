import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class PrimaryBase(DeclarativeBase):
    pass


class BanAppeal(PrimaryBase):
    __tablename__ = "ban_appeals"
    __table_args__ = (
        CheckConstraint("kind IN ('game','discord')"),
        CheckConstraint("state IN ('pending','approved','denied')"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    applicant_id: Mapped[int] = mapped_column(BigInteger, index=True)
    kind: Mapped[str] = mapped_column(String(12))
    state: Mapped[str] = mapped_column(String(12), default="pending")
    open_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    review_channel_id: Mapped[int] = mapped_column(BigInteger)
    review_message_id: Mapped[int | None] = mapped_column(BigInteger)
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receipts: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    delivered: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class AppealCounter(PrimaryBase):
    __tablename__ = "appeal_counters"
    kind: Mapped[str] = mapped_column(String(12), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AppealDraft(PrimaryBase):
    __tablename__ = "appeal_drafts"
    applicant_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    stage: Mapped[str] = mapped_column(String(20))
    snapshot: Mapped[dict] = mapped_column(JSON)
    dm_channel_id: Mapped[int] = mapped_column(BigInteger)
    prompt_message_id: Mapped[int | None] = mapped_column(BigInteger)
    last_message_id: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class PromotionApplication(PrimaryBase):
    __tablename__ = "promotion_applications"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(32), default="pending", server_default="pending")
    receipts: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger)
    feedback: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Suggestion(PrimaryBase):
    __tablename__ = "suggestions"
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(
        String(32), default="collecting", server_default="collecting"
    )
    review_message_id: Mapped[int | None] = mapped_column(BigInteger)
    response: Mapped[str | None] = mapped_column(Text)
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger)
    featured_message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerBase(DeclarativeBase):
    pass


class Proposal(PrimaryBase):
    __tablename__ = "proposals"
    __table_args__ = (
        CheckConstraint("status IN ('draft','submitted','passed','failed','vetoed')"),
        CheckConstraint("length(title) BETWEEN 1 AND 200"),
        CheckConstraint("length(body) BETWEEN 1 AND 4000"),
        UniqueConstraint("proposal_type", "motion_number", name="uq_proposals_type_number"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    guild_id: Mapped[int] = mapped_column(BigInteger)
    area: Mapped[str] = mapped_column(String(32))
    origin_area: Mapped[str | None] = mapped_column(String(32))
    author_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="draft", server_default="draft")
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    motion_number: Mapped[int | None] = mapped_column(BigInteger)
    proposal_type: Mapped[str] = mapped_column(
        String(32), default="motion", server_default="motion"
    )
    role_ids: Mapped[list[int]] = mapped_column(JSON, default=list, server_default="[]")
    attachment_links: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProposalCounter(PrimaryBase):
    __tablename__ = "proposal_counters"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger)


class Ballot(PrimaryBase):
    __tablename__ = "ballots"
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("proposals.id", ondelete="RESTRICT"), primary_key=True
    )
    required_ids: Mapped[list[int]] = mapped_column(JSON, default=list, server_default="[]")
    approve_count: Mapped[int] = mapped_column(default=0, server_default="0")
    reject_count: Mapped[int] = mapped_column(default=0, server_default="0")
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    displayed_version: Mapped[int] = mapped_column(default=0, server_default="0")
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Vote(PrimaryBase):
    __tablename__ = "votes"
    __table_args__ = (
        UniqueConstraint("proposal_id", "stage", "voter_id", name="uq_votes_stage_voter"),
        CheckConstraint("choice IN ('yes','no','abstain')"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposals.id", ondelete="RESTRICT"))
    voter_id: Mapped[int] = mapped_column(BigInteger)
    stage: Mapped[str] = mapped_column(String(32), default="initial", server_default="initial")
    choice: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProposalPost(PrimaryBase):
    """Durable submission receipt; uncertain delivery must never be blindly retried."""

    __tablename__ = "proposal_posts"
    __table_args__ = (CheckConstraint("state IN ('pending','sending','posted','uncertain')"),)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("proposals.id", ondelete="RESTRICT"), primary_key=True
    )
    request_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(PrimaryBase):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposals.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transition(PrimaryBase):
    __tablename__ = "transitions"
    __table_args__ = (UniqueConstraint("proposal_id", "area"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposals.id", ondelete="RESTRICT"))
    area: Mapped[str] = mapped_column(String(32))
    snapshot: Mapped[dict] = mapped_column(JSON)
    source_channel_id: Mapped[int] = mapped_column(BigInteger)
    source_message_id: Mapped[int] = mapped_column(BigInteger)
    storage_channel_id: Mapped[int] = mapped_column(BigInteger)
    storage_message_id: Mapped[int | None] = mapped_column(BigInteger)
    storage_state: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    next_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    next_message_id: Mapped[int | None] = mapped_column(BigInteger)
    next_state: Mapped[str] = mapped_column(String(16), default="skipped", server_default="skipped")
    activated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Publication(LedgerBase):
    """Independent approved snapshot; deliberately no cross-database foreign key."""

    __tablename__ = "publications"
    __table_args__ = (
        UniqueConstraint("proposal_id", "proposal_version"),
        CheckConstraint("length(content_sha256) = 64"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    proposal_version: Mapped[int]
    guild_id: Mapped[int] = mapped_column(BigInteger)
    approved_by: Mapped[int] = mapped_column(BigInteger)
    content: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PublicationRequest(PrimaryBase):
    __tablename__ = "publication_requests"
    __table_args__ = (UniqueConstraint("proposal_id", "proposal_version"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposals.id", ondelete="RESTRICT"))
    proposal_version: Mapped[int]
    transition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("transitions.id", ondelete="RESTRICT")
    )
    approved_by: Mapped[int] = mapped_column(BigInteger)
    snapshot: Mapped[dict] = mapped_column(JSON)
    community_guild_id: Mapped[int] = mapped_column(BigInteger)
    community_channel_id: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(24), default="pending", server_default="pending")
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PublicationDelivery(LedgerBase):
    __tablename__ = "publication_deliveries"
    publication_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("publications.id", ondelete="RESTRICT"), primary_key=True
    )
    community_guild_id: Mapped[int] = mapped_column(BigInteger)
    community_channel_id: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MessageTrackingScope(PrimaryBase):
    __tablename__ = "message_tracking_scopes"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    inventory_complete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class ObservedMessage(PrimaryBase):
    __tablename__ = "observed_messages"
    __table_args__ = (Index("ix_observed_messages_guild_author", "guild_id", "author_id"),)
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CommunityHistoryCursor(PrimaryBase):
    __tablename__ = "community_history_cursors"
    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    before_id: Mapped[int] = mapped_column(BigInteger, default=0)
    latest_id: Mapped[int] = mapped_column(BigInteger, default=0)
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(String(40), default="")


class DynoModerationRecord(PrimaryBase):
    __tablename__ = "dyno_moderation_records"
    __table_args__ = (Index("ix_dyno_records_target", "guild_id", "target_id", "kind"),)
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
