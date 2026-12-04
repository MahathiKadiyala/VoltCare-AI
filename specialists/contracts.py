from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.schemas import BookingRequestCreate, ComplaintCreate, EnquiryCreate

Intent = Literal["faq", "service", "enquiry", "booking", "complaint"]
SpecialistName = Literal["faq", "service", "enquiry", "booking", "complaint"]
ActivityAgentName = Literal[
    "supervisor", "faq", "service", "enquiry", "booking", "complaint"
]


class FaqQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=2000)


class ServiceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    service_code: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    vehicle_category: Literal["conventional", "electric"] | None = None


class CustomerConversationContext(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    conversation_id: UUID = Field(default_factory=uuid4)
    message: str = Field(default="", max_length=4000)
    requested_intent: Intent | None = None
    faq_query: FaqQuery | None = None
    service_query: ServiceQuery | None = None
    enquiry: EnquiryCreate | None = None
    booking_request: BookingRequestCreate | None = None
    complaint: ComplaintCreate | None = None

    @model_validator(mode="after")
    def validate_single_request(self) -> CustomerConversationContext:
        selected = [
            intent
            for intent, payload in (
                ("faq", self.faq_query),
                ("service", self.service_query),
                ("enquiry", self.enquiry),
                ("booking", self.booking_request),
                ("complaint", self.complaint),
            )
            if payload is not None
        ]
        if len(selected) > 1:
            raise ValueError("Provide at most one specialist request payload.")
        if selected and self.requested_intent not in (None, selected[0]):
            raise ValueError("The request payload must match requested_intent.")
        return self


class SpecialistExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent_name: SpecialistName
    execution_status: Literal["completed", "needs_input", "failed"]
    agent_response: str = Field(min_length=1, max_length=4000)
    reference: str | None = Field(default=None, max_length=64)


class EnquiryCreationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    service_request_reference: str
    status: Literal["PENDING_REVIEW"]
    estimated_price_minor: int
    currency: str
    estimate_is_sample: bool


class OwnerApprovalReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_reference: str
    service_request_reference: str
    status: Literal["AWAITING_AVAILABILITY", "PENDING_OWNER_APPROVAL"]
    proposed_slot_starts_at: datetime | None
    is_sample_slot: bool | None
    is_sample_estimate: bool
    proposal_id: UUID | None = None
    confirmed: Literal[False] = False


class ComplaintCreationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    status: Literal["OPEN"]


class AgentActivityRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    agent_name: ActivityAgentName
    intent: Intent | None = None
    execution_status: Literal["STARTED", "COMPLETED", "NEEDS_INPUT", "FAILED"]
    duration_ms: int | None = Field(default=None, ge=0)
