from __future__ import annotations

import hashlib
import hmac
import json
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from backend.booking_rules import assess_booking_priority
from backend.core.security import hash_token, new_session_token
from backend.customer_chat import (
    PublicChatRequest,
    PublicChatResponse,
    prepare_customer_turn,
)
from backend.dependencies import (
    enforce_rate_limit,
    get_agent_tools,
    get_customer_graph,
    get_storage,
)
from backend.schemas import (
    BookingRequestCreate,
    BookingRequestResponse,
    ComplaintCreate,
    ComplaintResponse,
    EnquiryCreate,
    EnquiryResponse,
    PublicServiceResponse,
)
from persistence.postgres_storage import PostgresStorage

router = APIRouter(tags=["public customer"])
_STATUS_QUERY = re.compile(r"\b(status|any update|check(?:ing)? (?:the )?status|decision)\b", re.IGNORECASE)


class TrackingCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reference: str = Field(min_length=8, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    contact_number: str = Field(min_length=10, max_length=10, pattern=r"^\d{10}$")


class TrackingVerifyRequest(TrackingCodeRequest):
    verification_code: str = Field(min_length=4, max_length=12, pattern=r"^\d+$")


def _submission_limit(request: Request) -> None:
    enforce_rate_limit(
        request,
        bucket="public-submission",
        limit=10,
        window_seconds=3600,
    )


def _tracking_limit(request: Request) -> None:
    enforce_rate_limit(
        request,
        bucket="public-tracking",
        limit=5,
        window_seconds=900,
    )


def _chat_limit(request: Request) -> None:
    enforce_rate_limit(
        request,
        bucket="public-chat",
        limit=30,
        window_seconds=60,
    )


def _chat_response(
    conversation_id,
    conversation_token: str | None,
    state: dict,
    storage: PostgresStorage | None = None,
) -> PublicChatResponse:
    booking_pending = bool(state.get("booking_pending"))
    agent_name = state.get("agent_name")
    if agent_name not in {"faq", "service", "enquiry", "booking", "complaint"}:
        agent_name = None

    reference = state.get("reference")
    if storage is not None and isinstance(reference, str):
        if state.get("intent") == "enquiry":
            status_result = storage.get_public_enquiry_status(reference)
            if status_result is not None:
                request_status = status_result.get("service_request_status")
                if request_status in {"ACCEPTED", "REJECTED"}:
                    state["agent_response"] = (
                        f"Your enquiry was {('accepted' if request_status == 'ACCEPTED' else 'rejected')}. "
                        f"Reference: {reference}."
                    )
        elif state.get("intent") == "complaint":
            status_result = storage.get_public_complaint_status(reference)
            if status_result is not None:
                complaint_status = status_result["complaint_status"]
                existing_response = state.get("agent_response")
                if (
                    state.get("agent_name") == "supervisor"
                    and isinstance(existing_response, str)
                    and "already recorded" in existing_response
                ):
                    state["agent_response"] = (
                        f"Your complaint was already recorded (Reference: {reference}, "
                        f"Status: {complaint_status}). Start a new conversation to submit "
                        "another complaint."
                    )
                else:
                    state["agent_response"] = (
                        f"Complaint status: {complaint_status}. Reference: {reference}. "
                        "This status is confirmed by the latest owner update."
                        if complaint_status in {"UNDER_REVIEW", "ESCALATED", "RESOLVED", "CLOSED"}
                        else f"Complaint received. Reference: {reference}. Status: {complaint_status}."
                    )

    if booking_pending:
        assistant_response = (
            "Your booking proposal is awaiting owner approval. "
            "No appointment is confirmed yet."
        )
        response_status = "awaiting_owner_approval"
    else:
        assistant_response = state.get("agent_response")
        execution_status = state.get("execution_status")
        if not isinstance(assistant_response, str) or not assistant_response:
            assistant_response = (
                "The assistant could not complete this request. Please try again later."
            )
            response_status = "unavailable"
        elif execution_status == "needs_input":
            response_status = "needs_input"
        elif execution_status == "failed":
            response_status = "unavailable"
        else:
            response_status = "completed"
        draft = state.get("chat_draft")
        if (
            response_status == "completed"
            and state.get("intent") == "service"
            and isinstance(draft, dict)
            and draft.get("vehicle_category")
        ):
            assistant_response += (
                " If you would like to request an appointment, tell me an exact "
                "preferred date and time."
            )

    return PublicChatResponse(
        conversation_id=conversation_id,
        conversation_token=conversation_token,
        assistant_response=assistant_response,
        agent_name=agent_name,
        requires_more_information=response_status == "needs_input",
        booking_awaiting_owner_approval=booking_pending,
        proposal_reference=(
            state.get("reference")
            if state.get("intent") == "booking"
            and isinstance(state.get("reference"), str)
            else None
        ),
        status=response_status,
    )


def _customer_turn_fingerprint(payload: PublicChatRequest, capability_token: str) -> str:
    canonical_payload = json.dumps(
        payload.model_dump(mode="json", exclude={"conversation_id"}, exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(
        capability_token.encode("ascii"),
        canonical_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _verified_followup_status(
    message: str,
    previous_state: dict | None,
    storage: PostgresStorage,
) -> str | None:
    if previous_state is None or _STATUS_QUERY.search(message) is None:
        return None
    reference = previous_state.get("reference")
    if not isinstance(reference, str):
        return None

    if previous_state.get("intent") == "enquiry":
        result = storage.get_public_enquiry_status(reference)
        if result is None:
            return None
        request_status = result.get("service_request_status")
        if request_status is None:
            return f"Your enquiry was received. Reference: {reference}."
        if request_status in {"ACCEPTED", "REJECTED"}:
            decision = "accepted" if request_status == "ACCEPTED" else "rejected"
            return f"Your enquiry was {decision}. Reference: {reference}."
        return (
            f"Your enquiry is received and its service request is "
            f"{request_status.replace('_', ' ').lower()}. Reference: {reference}."
        )

    if previous_state.get("intent") == "complaint":
        result = storage.get_public_complaint_status(reference)
        if result is None:
            return None
        return (
            f"Complaint status: {result['complaint_status']}. "
            f"Reference: {reference}. This status is confirmed by the latest owner update."
        )
    return None


@router.get("/health")
def public_health(storage: PostgresStorage = Depends(get_storage)) -> dict[str, str]:
    storage.health_check()
    return {"status": "ok"}


@router.get("/services", response_model=list[PublicServiceResponse])
def services(
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, object]]:
    return [
        item
        for item in storage.list_services(active_only=True)
    ]


@router.post(
    "/chat",
    response_model=PublicChatResponse,
    dependencies=[Depends(_chat_limit)],
)
def customer_chat(
    payload: PublicChatRequest,
    request: Request,
    response: Response,
    conversation_token: str | None = Header(
        default=None,
        alias="X-Conversation-Token",
        max_length=128,
    ),
    graph=Depends(get_customer_graph),
    tools=Depends(get_agent_tools),
) -> PublicChatResponse:
    response.headers["Cache-Control"] = "no-store"
    if payload.conversation_id is None:
        if conversation_token is not None:
            raise HTTPException(status_code=404, detail="Conversation is unavailable.")
        conversation_id = uuid4()
        conversation_token = new_session_token()
        capability_hash = hash_token(conversation_token)
        turn_fingerprint = _customer_turn_fingerprint(payload, conversation_token)
        previous_draft: dict[str, str] = {}
        previous_state = None
    else:
        if (
            conversation_token is None
            or re.fullmatch(r"[A-Za-z0-9_-]{32,128}", conversation_token) is None
        ):
            raise HTTPException(status_code=404, detail="Conversation is unavailable.")
        conversation_id = payload.conversation_id
        capability_hash = hash_token(conversation_token)
        turn_fingerprint = _customer_turn_fingerprint(payload, conversation_token)
        try:
            previous_state = graph.get_public_conversation(
                conversation_id,
                capability_hash,
                turn_fingerprint,
            )
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=404,
                detail="Conversation is unavailable.",
            ) from None
        previous_draft = previous_state["chat_draft"]
        if previous_state["booking_pending"]:
            return _chat_response(
                conversation_id,
                None,
                previous_state,
                getattr(tools, "storage", None),
            )
        if previous_state["duplicate_customer_turn"]:
            return _chat_response(
                conversation_id,
                None,
                previous_state,
                getattr(tools, "storage", None),
            )
        if previous_state["booking_proposal_exists"]:
            previous_state["agent_response"] = (
                str(previous_state.get("agent_response") or "")
                + " Start a new conversation to make another booking request."
            )
            return _chat_response(
                conversation_id,
                None,
                previous_state,
                getattr(tools, "storage", None),
            )

    status_response = _verified_followup_status(
        payload.message,
        previous_state,
        tools.storage,
    )
    turn = prepare_customer_turn(
        conversation_id=conversation_id,
        message=payload.message,
        context=payload.context,
        previous_draft=previous_draft,
        tools=tools,
        previous_execution_status=(
            previous_state.get("execution_status")
            if previous_state is not None
            else None
        ),
        previous_intent=(
            previous_state.get("intent")
            if previous_state is not None
            else None
        ),
        previous_reference=(
            previous_state.get("reference")
            if previous_state is not None
            else None
        ),
    )
    result = graph.invoke(
        turn.request,
        conversation_capability_hash=capability_hash,
        customer_turn_fingerprint=turn_fingerprint,
        chat_draft=turn.chat_draft,
        intake_response=turn.intake_response,
        status_response=status_response,
    )
    try:
        state = graph.get_public_conversation(
            conversation_id,
            capability_hash,
            turn_fingerprint,
        )
    except (ValueError, TypeError):
        request.app.state.logger.error("Customer chat state could not be verified.")
        raise HTTPException(
            status_code=503,
            detail="Customer conversation services are temporarily unavailable.",
        ) from None
    if not state.get("agent_response") and isinstance(result, dict):
        state["agent_response"] = result.get("agent_response")
    return _chat_response(
        conversation_id,
        conversation_token if payload.conversation_id is None else None,
        state,
        getattr(tools, "storage", None),
    )


@router.post(
    "/enquiries",
    response_model=EnquiryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_submission_limit)],
)
def submit_enquiry(
    payload: EnquiryCreate,
    storage: PostgresStorage = Depends(get_storage),
) -> EnquiryResponse:
    result = storage.submit_enquiry(payload.model_dump())
    return EnquiryResponse(
        reference=result["enquiry_reference"],
        service_request_reference=result["service_request_reference"],
        status=result["status"],
        estimated_price_minor=result["estimated_price_minor"],
        currency=result["currency"],
        estimate_is_sample=result["estimate_is_sample"],
        message="Your enquiry was received and is awaiting business review.",
    )


@router.post(
    "/booking-requests",
    response_model=BookingRequestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_submission_limit)],
)
def submit_booking_request(
    payload: BookingRequestCreate,
    storage: PostgresStorage = Depends(get_storage),
) -> BookingRequestResponse:
    priority, reason = assess_booking_priority(payload.issue_description)
    result = storage.submit_booking_request(
        payload.model_dump(),
        priority_category=priority,
        priority_reason=reason,
    )
    has_slot = result["proposed_slot_starts_at"] is not None
    message = (
        "Your booking proposal was submitted for owner approval. The proposed time is not "
        "confirmed."
        if has_slot
        else "Your request was received, but no configured slot matched. No appointment is reserved."
    )
    return BookingRequestResponse(
        reference=result["booking_reference"],
        service_request_reference=result["service_request_reference"],
        status=result["status"],
        proposed_slot_starts_at=result["proposed_slot_starts_at"],
        is_sample_slot=result["is_sample_slot"],
        is_sample_estimate=result["is_sample_estimate"],
        confirmed=False,
        message=message,
    )


@router.post(
    "/complaints",
    response_model=ComplaintResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_submission_limit)],
)
def submit_complaint(
    payload: ComplaintCreate,
    storage: PostgresStorage = Depends(get_storage),
) -> ComplaintResponse:
    result = storage.submit_complaint(payload.model_dump())
    return ComplaintResponse(
        reference=result["reference"],
        status=result["status"],
        message="Your complaint was recorded for business review; it is not marked resolved.",
    )


@router.post(
    "/tracking/request-code",
    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    dependencies=[Depends(_tracking_limit)],
)
def tracking_code_unavailable(_payload: TrackingCodeRequest) -> None:
    raise HTTPException(
        status_code=503,
        detail="Request tracking verification is unavailable until a delivery channel is configured.",
    )


@router.post(
    "/tracking/verify",
    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    dependencies=[Depends(_tracking_limit)],
)
def tracking_unavailable(_payload: TrackingVerifyRequest) -> None:
    raise HTTPException(
        status_code=503,
        detail="Request tracking verification is unavailable until a delivery channel is configured.",
    )
