from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("length(trim(name)) >= 2", name="name_not_blank"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    contact_number: Mapped[str] = mapped_column(String(32), nullable=False)
    contact_email: Mapped[str | None] = mapped_column(String(254))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CustomerVehicle(Base):
    __tablename__ = "customer_vehicles"
    __table_args__ = (
        CheckConstraint(
            "vehicle_category IN ('conventional', 'electric')",
            name="valid_vehicle_category",
        ),
        CheckConstraint(
            "(vehicle_category = 'conventional' AND fuel_type IN ('petrol', 'diesel')) "
            "OR (vehicle_category = 'electric' AND fuel_type IS NULL)",
            name="fuel_matches_vehicle_category",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_category: Mapped[str] = mapped_column(String(20), nullable=False)
    fuel_type: Mapped[str | None] = mapped_column(String(20))
    make: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("vehicle_category IN ('conventional', 'electric')", name="valid_vehicle_category"),
        CheckConstraint("estimated_price_minor >= 0", name="nonnegative_price"),
        CheckConstraint("length(currency) = 3", name="valid_currency_code"),
        CheckConstraint(
            "(configuration_source = 'SAMPLE' AND is_sample) "
            "OR (configuration_source IN ('BUSINESS', 'IMPORTED') AND NOT is_sample)",
            name="sample_source_matches_flag",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    service_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    vehicle_category: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR", server_default="INR")
    configuration_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="BUSINESS", server_default="BUSINESS"
    )
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Enquiry(Base):
    __tablename__ = "enquiries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('SUBMITTED', 'CONVERTED', 'CLOSED')",
            name="valid_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_reference: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customer_vehicles.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("services.id", ondelete="RESTRICT")
    )
    issue_description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="SUBMITTED", server_default="SUBMITTED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ServiceRequest(Base):
    __tablename__ = "service_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_REVIEW', 'ACCEPTED', 'REJECTED', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED')",
            name="valid_status",
        ),
        CheckConstraint(
            "estimated_price_minor IS NULL OR estimated_price_minor >= 0",
            name="nonnegative_estimate",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_reference: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    enquiry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("enquiries.id", ondelete="RESTRICT"), unique=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customer_vehicles.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("services.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    issue_description: Mapped[str] = mapped_column(Text, nullable=False)
    preferred_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_price_minor: Mapped[int | None] = mapped_column(Integer)
    estimate_is_sample: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="PENDING_REVIEW", server_default="PENDING_REVIEW", index=True
    )
    legacy_status: Mapped[str | None] = mapped_column(String(40))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AppointmentSlot(Base):
    __tablename__ = "appointment_slots"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="valid_time_range"),
        CheckConstraint(
            "(configuration_source = 'SAMPLE' AND is_sample) "
            "OR (configuration_source IN ('BUSINESS', 'IMPORTED') AND NOT is_sample)",
            name="sample_source_matches_flag",
        ),
        Index("ix_appointment_slots_starts_enabled", "starts_at", postgresql_where=text("is_enabled")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slot_code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("services.id", ondelete="RESTRICT")
    )
    vehicle_category: Mapped[str | None] = mapped_column(String(20))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    configuration_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="BUSINESS", server_default="BUSINESS"
    )
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class BookingProposal(Base):
    __tablename__ = "booking_proposals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('AWAITING_AVAILABILITY', 'PENDING_OWNER_APPROVAL', 'APPROVED', 'REJECTED', "
            "'ALTERNATIVE_PROPOSED', 'EXPIRED')",
            name="valid_status",
        ),
        CheckConstraint(
            "priority_category IN ('CRITICAL', 'URGENT', 'NORMAL', 'FLEXIBLE')",
            name="valid_priority",
        ),
        CheckConstraint("length(trim(priority_reason)) > 0", name="priority_reason_required"),
        CheckConstraint(
            "assessment_source IN ('RULES', 'AGENT', 'OWNER_OVERRIDE')",
            name="valid_assessment_source",
        ),
        CheckConstraint(
            "requested_end_at IS NULL OR requested_start_at IS NULL "
            "OR requested_end_at >= requested_start_at",
            name="valid_requested_window",
        ),
        Index(
            "ix_booking_proposals_pending_created",
            "created_at",
            postgresql_where=text("status = 'PENDING_OWNER_APPROVAL'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_reference: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    service_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("service_requests.id", ondelete="RESTRICT"), index=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customer_vehicles.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("services.id", ondelete="RESTRICT"), nullable=False
    )
    requested_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proposed_slot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("appointment_slots.id", ondelete="RESTRICT")
    )
    priority_category: Mapped[str] = mapped_column(String(16), nullable=False)
    priority_reason: Mapped[str] = mapped_column(Text, nullable=False)
    assessment_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    assessment_source: Mapped[str] = mapped_column(String(20), nullable=False)
    graph_thread_id: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="PENDING_OWNER_APPROVAL",
        server_default="PENDING_OWNER_APPROVAL",
        index=True,
    )
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("owner_accounts.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('CONFIRMED', 'RESCHEDULE_PENDING', 'CANCELLED', 'IN_PROGRESS', 'COMPLETED')",
            name="valid_status",
        ),
        Index(
            "uq_bookings_active_slot",
            "slot_id",
            unique=True,
            postgresql_where=text(
                "status IN ('CONFIRMED', 'RESCHEDULE_PENDING', 'IN_PROGRESS', 'COMPLETED')"
            ),
        ),
        Index("ix_bookings_starts_status", "slot_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_reference: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("booking_proposals.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    slot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("appointment_slots.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customer_vehicles.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("services.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CONFIRMED", server_default="CONFIRMED"
    )
    approved_by_owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("owner_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Complaint(Base):
    __tablename__ = "complaints"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN', 'UNDER_REVIEW', 'ESCALATED', 'RESOLVED', 'CLOSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "severity IN ('NORMAL', 'URGENT', 'CRITICAL')",
            name="valid_severity",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_reference: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customer_vehicles.id", ondelete="RESTRICT"), nullable=False
    )
    service_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("service_requests.id", ondelete="RESTRICT")
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="NORMAL", server_default="NORMAL")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN", server_default="OPEN", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class OwnerAccount(Base):
    __tablename__ = "owner_accounts"
    __table_args__ = (
        Index(
            "uq_owner_accounts_authorized",
            "is_authorized",
            unique=True,
            postgresql_where=text("is_authorized"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_authorized: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OwnerSession(Base):
    __tablename__ = "owner_sessions"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="valid_expiry"),
        CheckConstraint("length(token_hash) = 64", name="valid_token_hash"),
        CheckConstraint("length(csrf_token_hash) = 64", name="valid_csrf_hash"),
        Index("ix_owner_sessions_owner_expiry", "owner_id", "expires_at"),
        Index("ix_owner_sessions_active_expiry", "expires_at", postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("owner_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StatusHistory(Base):
    __tablename__ = "status_history"
    __table_args__ = (
        CheckConstraint(
            "("
            "entity_type = 'ENQUIRY' AND enquiry_id IS NOT NULL AND service_request_id IS NULL "
            "AND booking_proposal_id IS NULL AND booking_id IS NULL AND complaint_id IS NULL"
            ") OR ("
            "entity_type = 'SERVICE_REQUEST' AND enquiry_id IS NULL AND service_request_id IS NOT NULL "
            "AND booking_proposal_id IS NULL AND booking_id IS NULL AND complaint_id IS NULL"
            ") OR ("
            "entity_type = 'BOOKING_PROPOSAL' AND enquiry_id IS NULL AND service_request_id IS NULL "
            "AND booking_proposal_id IS NOT NULL AND booking_id IS NULL AND complaint_id IS NULL"
            ") OR ("
            "entity_type = 'BOOKING' AND enquiry_id IS NULL AND service_request_id IS NULL "
            "AND booking_proposal_id IS NULL AND booking_id IS NOT NULL AND complaint_id IS NULL"
            ") OR ("
            "entity_type = 'COMPLAINT' AND enquiry_id IS NULL AND service_request_id IS NULL "
            "AND booking_proposal_id IS NULL AND booking_id IS NULL AND complaint_id IS NOT NULL"
            ")",
            name="exactly_one_matching_entity",
        ),
        CheckConstraint(
            "actor_type IN ('CUSTOMER', 'OWNER', 'SYSTEM', 'AGENT', 'MIGRATION')",
            name="valid_actor_type",
        ),
        CheckConstraint(
            "(actor_type = 'OWNER' AND owner_account_id IS NOT NULL) "
            "OR (actor_type <> 'OWNER' AND owner_account_id IS NULL)",
            name="owner_actor_reference",
        ),
        UniqueConstraint("idempotency_key", name="status_history_idempotency"),
        Index("ix_status_history_entity_created", "entity_type", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    enquiry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("enquiries.id", ondelete="RESTRICT")
    )
    service_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("service_requests.id", ondelete="RESTRICT")
    )
    booking_proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("booking_proposals.id", ondelete="RESTRICT")
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("bookings.id", ondelete="RESTRICT")
    )
    complaint_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("complaints.id", ondelete="RESTRICT")
    )
    old_status: Mapped[str | None] = mapped_column(String(32))
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("owner_accounts.id", ondelete="RESTRICT")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AgentActivity(Base):
    __tablename__ = "agent_activity"
    __table_args__ = (
        CheckConstraint(
            "agent_name IN ('supervisor', 'faq', 'service', 'enquiry', 'booking', 'complaint')",
            name="valid_agent_name",
        ),
        CheckConstraint(
            "execution_status IN ('STARTED', 'COMPLETED', 'NEEDS_INPUT', 'FAILED')",
            name="valid_execution_status",
        ),
        Index("ix_agent_activity_created_agent", "created_at", "agent_name"),
        Index("ix_agent_activity_conversation", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[str] = mapped_column(String(100), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(16), nullable=False)
    intent: Mapped[str | None] = mapped_column(String(24))
    execution_status: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    sanitized_summary: Mapped[str | None] = mapped_column(String(500))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'DELIVERED', 'DEAD')",
            name="valid_status",
        ),
        CheckConstraint("attempt_count >= 0", name="nonnegative_attempt_count"),
        Index("ix_outbox_pending", "available_at", "created_at", postgresql_where=text("status = 'PENDING'")),
        Index("ix_outbox_expired_lease", "lease_until", postgresql_where=text("status = 'PROCESSING'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", server_default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RequestTrackingChallenge(Base):
    __tablename__ = "request_tracking_challenges"
    __table_args__ = (
        CheckConstraint(
            "("
            "target_type = 'ENQUIRY' AND enquiry_id IS NOT NULL AND service_request_id IS NULL "
            "AND booking_id IS NULL AND complaint_id IS NULL"
            ") OR ("
            "target_type = 'SERVICE_REQUEST' AND enquiry_id IS NULL AND service_request_id IS NOT NULL "
            "AND booking_id IS NULL AND complaint_id IS NULL"
            ") OR ("
            "target_type = 'BOOKING' AND enquiry_id IS NULL AND service_request_id IS NULL "
            "AND booking_id IS NOT NULL AND complaint_id IS NULL"
            ") OR ("
            "target_type = 'COMPLAINT' AND enquiry_id IS NULL AND service_request_id IS NULL "
            "AND booking_id IS NULL AND complaint_id IS NOT NULL"
            ")",
            name="exactly_one_matching_target",
        ),
        CheckConstraint("attempt_count >= 0", name="nonnegative_attempt_count"),
        Index("ix_tracking_challenges_expiry", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    enquiry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("enquiries.id", ondelete="CASCADE")
    )
    service_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("service_requests.id", ondelete="CASCADE")
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("bookings.id", ondelete="CASCADE")
    )
    complaint_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("complaints.id", ondelete="CASCADE")
    )
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
