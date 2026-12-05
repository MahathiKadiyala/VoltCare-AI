from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.dependencies import current_owner, current_owner_for_write, get_storage
from backend.owner_assistant import handle_owner_assistant_message
from backend.schemas import (
    ActivityOwnerResponse,
    BookingDecisionResponse,
    BookingOwnerResponse,
    BookingProposalDecision,
    BookingProposalOwnerResponse,
    BookingReschedule,
    BookingRescheduleResponse,
    BookingStatusUpdate,
    ComplaintCreate,
    ComplaintOwnerResponse,
    ComplaintResponse,
    ComplaintStatusUpdate,
    DashboardResponse,
    EnquiryCreate,
    EnquiryOwnerResponse,
    EnquiryResponse,
    EnquiryStatusUpdate,
    OwnerAssistantRequest,
    OwnerAssistantResponse,
    OwnerIdentity,
    ServiceCreate,
    ServiceOwnerResponse,
    ServiceRequestStatusUpdate,
    ServiceRequestOwnerResponse,
    ServiceUpdate,
    SlotCreate,
    SlotEnabledUpdate,
    SlotOwnerResponse,
    SlotCreatedResponse,
    StatusChangeResponse,
)
from persistence.postgres_storage import PostgresStorage

router = APIRouter(prefix="/owner", tags=["owner management"])


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard(
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> dict[str, int]:
    return storage.dashboard_counts()


@router.get("/enquiries", response_model=list[EnquiryOwnerResponse])
def enquiries(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_enquiries(limit, offset)


@router.post("/enquiries", response_model=dict[str, Any], status_code=201)
def create_enquiry(
    payload: EnquiryCreate,
    _owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> dict[str, Any]:
    result = storage.submit_enquiry(payload.model_dump(mode="python"))
    return {
        "reference": result["enquiry_reference"],
        "status": result["status"],
        "message": "Enquiry saved.",
    }


@router.patch("/enquiries/{enquiry_id}/status", response_model=StatusChangeResponse)
def update_enquiry_status(
    enquiry_id: UUID,
    payload: EnquiryStatusUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> StatusChangeResponse:
    status_value = storage.set_enquiry_service_decision(
        enquiry_id,
        payload.status,
        owner.id,
        payload.reason,
    )
    return StatusChangeResponse(status=status_value)


@router.get("/service-requests", response_model=list[ServiceRequestOwnerResponse])
def service_requests(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_service_requests(limit, offset)


@router.patch(
    "/service-requests/{request_id}/status",
    response_model=StatusChangeResponse,
)
def update_service_request_status(
    request_id: UUID,
    payload: ServiceRequestStatusUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> StatusChangeResponse:
    if payload.status in {"ACCEPTED", "REJECTED"}:
        status_value = storage.set_service_request_decision(
            request_id,
            payload.status,
            owner.id,
            payload.reason,
        )
    else:
        status_value = storage.update_service_request_progress(
            request_id,
            payload.status,
            owner.id,
            payload.reason,
        )
    return StatusChangeResponse(status=status_value)


@router.get("/booking-proposals", response_model=list[BookingProposalOwnerResponse])
def booking_proposals(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_booking_proposals(limit, offset)


@router.post(
    "/booking-proposals/{proposal_id}/decision",
    response_model=BookingDecisionResponse,
)
def decide_booking_proposal(
    proposal_id: UUID,
    payload: BookingProposalDecision,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> BookingDecisionResponse:
    if payload.decision == "APPROVE":
        result = storage.approve_booking_proposal(
            proposal_id,
            owner.id,
            payload.reason,
        )
        decision = "APPROVED"
        booking_id = result.booking_id
        outbox_event_id = result.outbox_event_id
    else:
        outbox_event_id = storage.reject_booking_proposal(
            proposal_id,
            owner.id,
            payload.reason,
        )
        decision = "REJECTED"
        booking_id = None
    return BookingDecisionResponse(
        decision=decision,
        booking_id=booking_id,
        outbox_event_id=outbox_event_id,
        outbox_status=storage.get_outbox_status(outbox_event_id),
        workflow_resumption="DEFERRED",
    )


@router.get("/bookings", response_model=list[BookingOwnerResponse])
def bookings(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_bookings(limit, offset)


@router.patch("/bookings/{booking_id}/status", response_model=StatusChangeResponse)
def update_booking_status(
    booking_id: UUID,
    payload: BookingStatusUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> StatusChangeResponse:
    status_value = storage.set_booking_status(
        booking_id,
        payload.status,
        owner.id,
        payload.reason,
    )
    return StatusChangeResponse(status=status_value)


@router.post(
    "/bookings/{booking_id}/reschedule",
    response_model=BookingRescheduleResponse,
)
def reschedule_booking(
    booking_id: UUID,
    payload: BookingReschedule,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> BookingRescheduleResponse:
    result = storage.reschedule_booking(
        booking_id,
        payload.slot_id,
        owner.id,
        payload.reason,
    )
    return BookingRescheduleResponse(**result)


@router.get("/complaints", response_model=list[ComplaintOwnerResponse])
def complaints(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_complaints(limit, offset)


@router.post("/complaints", response_model=ComplaintResponse, status_code=201)
def create_complaint(
    payload: ComplaintCreate,
    _owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> ComplaintResponse:
    result = storage.submit_complaint(payload.model_dump(mode="python"))
    return ComplaintResponse(
        reference=result["reference"],
        status=result["status"],
        message="Complaint registered.",
    )


@router.patch("/complaints/{complaint_id}/status", response_model=StatusChangeResponse)
def update_complaint_status(
    complaint_id: UUID,
    payload: ComplaintStatusUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> StatusChangeResponse:
    status_value = storage.set_complaint_status(
        complaint_id,
        payload.status,
        owner.id,
        payload.reason,
    )
    return StatusChangeResponse(status=status_value)


@router.get("/services", response_model=list[ServiceOwnerResponse])
def services(
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_services(active_only=False)


@router.post("/services", response_model=ServiceOwnerResponse, status_code=201)
def create_service(
    payload: ServiceCreate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> dict[str, Any]:
    return storage.create_service(owner.id, payload.model_dump())


@router.patch("/services/{service_id}", response_model=ServiceOwnerResponse)
def update_service(
    service_id: UUID,
    payload: ServiceUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    return storage.update_service(service_id, owner.id, changes)


@router.get("/slots", response_model=list[SlotOwnerResponse])
def slots(
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_slots()


@router.post("/slots", response_model=SlotCreatedResponse, status_code=201)
def create_slot(
    payload: SlotCreate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> dict[str, Any]:
    return storage.create_slot(owner.id, payload.model_dump())


@router.patch("/slots/{slot_id}", response_model=StatusChangeResponse)
def update_slot(
    slot_id: UUID,
    payload: SlotEnabledUpdate,
    owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> StatusChangeResponse:
    result = storage.set_slot_enabled(slot_id, owner.id, payload.is_enabled)
    return StatusChangeResponse(status="ENABLED" if result["is_enabled"] else "DISABLED")


@router.get("/agent-activity", response_model=list[ActivityOwnerResponse])
def agent_activity(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _owner: OwnerIdentity = Depends(current_owner),
    storage: PostgresStorage = Depends(get_storage),
) -> list[dict[str, Any]]:
    return storage.list_agent_activity(limit, offset)


@router.post("/assistant", response_model=OwnerAssistantResponse)
def owner_assistant(
    payload: OwnerAssistantRequest,
    _owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> OwnerAssistantResponse:
    return handle_owner_assistant_message(payload.message, storage)
