from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from specialists.models import CustomerVehicle


class CustomerRequest(CustomerVehicle):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    contact_email: str | None = Field(default=None, max_length=254)

    @field_validator("contact_email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is None:
            raise ValueError("Enter a valid contact email address.")
        return value


class EnquiryCreate(CustomerRequest):
    service_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    issue_description: str = Field(min_length=5, max_length=2000)
    preferred_date: datetime | None = None

    @field_validator("preferred_date")
    @classmethod
    def require_aware_preferred_date(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("preferred_date must include a timezone.")
        return value


class BookingRequestCreate(CustomerRequest):
    service_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    issue_description: str = Field(min_length=5, max_length=2000)
    requested_start_at: datetime
    requested_end_at: datetime | None = None

    @field_validator("requested_start_at", "requested_end_at")
    @classmethod
    def require_aware_dates(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Appointment times must include a timezone.")
        return value

    @model_validator(mode="after")
    def validate_requested_window(self) -> BookingRequestCreate:
        if self.requested_start_at <= datetime.now(timezone.utc):
            raise ValueError("requested_start_at must be in the future.")
        if (
            self.requested_end_at is not None
            and self.requested_end_at < self.requested_start_at
        ):
            raise ValueError("requested_end_at must be after requested_start_at.")
        return self


_GENERIC_COMPLAINT_PHRASES = frozenset(
    {
        "complaint",
        "a complaint",
        "my complaint",
        "new complaint",
        "file a complaint",
        "file complaint",
        "file my complaint",
        "make a complaint",
        "make complaint",
        "make my complaint",
        "submit a complaint",
        "submit complaint",
        "submit my complaint",
        "record a complaint",
        "record complaint",
        "record my complaint",
        "log a complaint",
        "register a complaint",
        "raise a complaint",
        "lodge a complaint",
        "escalate a complaint",
        "escalate my complaint",
        "escalate this issue",
        "escalate issue",
        "i need to file a complaint",
        "i want to file a complaint",
        "i would like to file a complaint",
        "i'd like to file a complaint",
        "i need to make a complaint",
        "i want to make a complaint",
        "i would like to make a complaint",
        "i'd like to make a complaint",
        "i need to submit a complaint",
        "i want to submit a complaint",
        "i would like to submit a complaint",
        "i'd like to submit a complaint",
        "i need to record a complaint",
        "i want to record a complaint",
        "i have a complaint",
        "i have a complaint to file",
        "i have a complaint to make",
        "i have a complaint to submit",
        "i want to complain",
        "i need to complain",
        "i would like to complain",
        "i'd like to complain",
        "please file a complaint",
        "please file my complaint",
        "please make a complaint",
        "please submit a complaint",
        "please submit my complaint",
        "please record a complaint",
        "please record my complaint",
        "help me file a complaint",
        "i need help filing a complaint",
        "i need help with a complaint",
        "can i file a complaint",
        "how do i file a complaint",
        "i have an unresolved issue",
        "unresolved issue",
        "no description",
        "not provided",
        "placeholder",
        "complaint description",
        "complaint details",
        "details pending",
        "see above",
        "same as above",
    }
)
_COMPLAINT_INTENT_PREFIX = re.compile(
    r"^\s*(?:(?:hello|hi|hey)\b[,!\s]*)?"
    r"(?:please\s+)?"
    r"(?:(?:i\s+(?:just\s+)?(?:want|would\s+like|'d\s+like|need)\s+to|"
    r"i\s+am\s+(?:calling|writing|messaging)\s+to|"
    r"can\s+i|could\s+i|how\s+(?:do|can)\s+i)\s+)?"
    r"(?:(?:help\s+me\s+)?(?:file|make|submit|record|log|register|raise|lodge|escalate)\s+)?"
    r"(?:(?:a|an|my|this)\s+)?"
    r"(?:new\s+)?(?:complaint|complain)"
    r"(?:\s+(?:is\s+that|is|about|regarding|for|with|on))?"
    r"\s*[:.,;!?-]*\s*",
    re.IGNORECASE,
)
_I_HAVE_COMPLAINT_PREFIX = re.compile(
    r"^\s*(?:(?:hello|hi|hey)\b[,!\s]*)?"
    r"(?:i\s+have\s+(?:a|an)\s+(?:new\s+)?complaint"
    r"(?:\s+(?:to\s+(?:file|make|submit|record)|about|regarding|for|with|on))?"
    r"\s*[:.,;!?-]*\s*)",
    re.IGNORECASE,
)


def _normalize_generic_key(value: str) -> str:
    collapsed = re.sub(r"\s+", " ", value).strip().casefold()
    return collapsed.strip(" \t\r\n.,!?:;-'\"")


def extract_meaningful_complaint_description(value: str) -> str | None:
    """Return complaint details with generic intent-only phrases removed, or None."""
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned:
        return None
    if _normalize_generic_key(cleaned) in _GENERIC_COMPLAINT_PHRASES:
        return None

    previous = None
    while cleaned and cleaned != previous:
        previous = cleaned
        cleaned = _I_HAVE_COMPLAINT_PREFIX.sub("", cleaned).strip()
        cleaned = _COMPLAINT_INTENT_PREFIX.sub("", cleaned).strip()
        cleaned = cleaned.lstrip(" \t\r\n.,;:-").rstrip(" \t\r\n,;:-")

    if len(cleaned) < 5 or _normalize_generic_key(cleaned) in _GENERIC_COMPLAINT_PHRASES:
        return None
    return cleaned


def is_generic_complaint_description(value: str) -> bool:
    """Return True when a complaint description contains only generic placeholder text."""
    return extract_meaningful_complaint_description(value) is None


class ComplaintCreate(CustomerRequest):
    category: Literal["SERVICE_QUALITY", "BILLING", "STAFF", "VEHICLE_ISSUE", "OTHER"]
    description: str = Field(min_length=5, max_length=4000)

    @field_validator("description")
    @classmethod
    def require_specific_description(cls, value: str) -> str:
        if is_generic_complaint_description(value):
            raise ValueError(
                "Please provide a specific description of the complaint."
            )
        return value


class OwnerLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.lower()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is None:
            raise ValueError("Enter a valid email address.")
        return value


class OwnerIdentity(BaseModel):
    id: UUID
    email: str


class OwnerLoginResponse(BaseModel):
    owner: OwnerIdentity
    csrf_token: str


class CsrfResponse(BaseModel):
    csrf_token: str


class PublicServiceResponse(BaseModel):
    id: UUID
    service_code: str
    name: str
    vehicle_category: str
    description: str
    estimated_price_minor: int
    currency: str
    is_sample: bool
    configuration_source: str


class EnquiryResponse(BaseModel):
    reference: str
    service_request_reference: str
    status: str
    estimated_price_minor: int
    currency: str
    estimate_is_sample: bool
    message: str


class BookingRequestResponse(BaseModel):
    reference: str
    service_request_reference: str
    status: str
    proposed_slot_starts_at: datetime | None
    is_sample_slot: bool | None
    is_sample_estimate: bool
    confirmed: bool
    message: str


class ComplaintResponse(BaseModel):
    reference: str
    status: str
    message: str


class ReferenceResponse(BaseModel):
    reference: str
    status: str


class EnquiryOwnerResponse(BaseModel):
    id: UUID
    reference: str
    status: str
    issue_description: str | None
    created_at: datetime
    customer_name: str
    contact_number: str
    contact_email: str | None
    vehicle_make: str
    vehicle_model: str
    service_code: str | None
    service_name: str | None
    service_request_id: UUID | None
    service_request_reference: str | None
    service_request_status: str | None


class ServiceRequestOwnerResponse(BaseModel):
    id: UUID
    reference: str
    status: str
    issue_description: str
    preferred_date: datetime | None
    estimated_price_minor: int | None
    estimate_is_sample: bool
    created_at: datetime
    customer_name: str
    contact_number: str
    contact_email: str | None
    vehicle_make: str
    vehicle_model: str
    service_code: str
    service_name: str


class BookingProposalOwnerResponse(BaseModel):
    id: UUID
    reference: str
    status: str
    requested_start_at: datetime | None
    requested_end_at: datetime | None
    priority_category: str
    priority_reason: str
    assessment_at: datetime
    assessment_source: str
    proposed_slot_starts_at: datetime | None
    is_sample_slot: bool | None
    customer_name: str
    contact_number: str
    vehicle_make: str
    vehicle_model: str
    service_code: str
    service_name: str
    created_at: datetime


class BookingOwnerResponse(BaseModel):
    id: UUID
    reference: str
    status: str
    starts_at: datetime
    ends_at: datetime
    confirmed_at: datetime
    customer_name: str
    contact_number: str
    vehicle_make: str
    vehicle_model: str
    service_code: str
    service_name: str


class ComplaintOwnerResponse(BaseModel):
    id: UUID
    reference: str
    status: str
    category: str
    severity: str
    description: str
    created_at: datetime
    customer_name: str
    contact_number: str
    vehicle_make: str
    vehicle_model: str


class ServiceOwnerResponse(PublicServiceResponse):
    is_active: bool


class SlotOwnerResponse(BaseModel):
    id: UUID
    slot_code: str
    service_code: str | None
    vehicle_category: str | None
    starts_at: datetime
    ends_at: datetime
    is_enabled: bool
    is_booked: bool
    is_sample: bool
    configuration_source: str


class ActivityOwnerResponse(BaseModel):
    id: UUID
    agent_name: str
    intent: str | None
    execution_status: str
    duration_ms: int | None
    created_at: datetime


class DashboardResponse(BaseModel):
    pending_enquiries: int
    pending_service_requests: int
    pending_booking_proposals: int
    open_complaints: int


class EnquiryStatusUpdate(BaseModel):
    status: Literal["ACCEPTED", "REJECTED"]
    reason: str | None = Field(default=None, max_length=1000)


class ServiceRequestStatusUpdate(BaseModel):
    status: Literal[
        "ACCEPTED",
        "REJECTED",
        "IN_PROGRESS",
        "COMPLETED",
        "CANCELLED",
    ]
    reason: str | None = Field(default=None, max_length=1000)


class ComplaintStatusUpdate(BaseModel):
    status: Literal["UNDER_REVIEW", "ESCALATED", "RESOLVED", "CLOSED"]
    reason: str | None = Field(default=None, max_length=1000)


class BookingStatusUpdate(BaseModel):
    status: Literal["IN_PROGRESS", "CANCELLED", "COMPLETED"]
    reason: str | None = Field(default=None, max_length=1000)


class BookingReschedule(BaseModel):
    slot_id: UUID
    reason: str | None = Field(default=None, max_length=1000)


class BookingProposalDecision(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    reason: str | None = Field(default=None, max_length=1000)


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, min_length=5, max_length=4000)
    estimated_price_minor: int | None = Field(default=None, ge=0)
    is_active: bool | None = None

    @model_validator(mode="after")
    def require_change(self) -> ServiceUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one service field must be provided.")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Service updates cannot set fields to null.")
        return self


class SlotEnabledUpdate(BaseModel):
    is_enabled: bool


class BookingDecisionResponse(BaseModel):
    decision: str
    booking_id: UUID | None
    outbox_event_id: UUID
    outbox_status: Literal["PENDING", "PROCESSING", "DELIVERED", "DEAD"]
    workflow_resumption: Literal["DEFERRED"]


class StatusChangeResponse(BaseModel):
    status: str


class BookingRescheduleResponse(BaseModel):
    booking_id: UUID
    status: str
    starts_at: datetime
    ends_at: datetime


class ServiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    service_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    vehicle_category: Literal["conventional", "electric"]
    description: str = Field(min_length=5, max_length=4000)
    estimated_price_minor: int = Field(ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")


class SlotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    slot_code: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    starts_at: datetime
    ends_at: datetime
    service_code: str | None = Field(default=None, max_length=64)
    vehicle_category: Literal["conventional", "electric"] | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def require_aware_slot_times(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Slot times must include a timezone.")
        return value

    @model_validator(mode="after")
    def validate_slot_window(self) -> SlotCreate:
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at.")
        if self.starts_at <= datetime.now(timezone.utc):
            raise ValueError("starts_at must be in the future.")
        if self.service_code is None and self.vehicle_category is None:
            raise ValueError("Specify a service_code or vehicle_category.")
        return self


class SlotCreatedResponse(BaseModel):
    id: UUID
    slot_code: str
    starts_at: datetime
    ends_at: datetime
    is_enabled: bool
    is_sample: bool


class OwnerAssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)


class OwnerAssistantActionProposal(BaseModel):
    action_type: str
    target_id: str
    label: str
    summary: str
    endpoint: str
    method: Literal["POST", "PATCH"]
    payload: dict[str, Any]


class OwnerAssistantResponse(BaseModel):
    reply: str
    intent: str
    proposed_action: OwnerAssistantActionProposal | None = None


