from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from persistence.postgres_storage import (
    BookingProposalConflictError,
    InvalidInputError,
    RecordNotFoundError,
)
from specialists.models import BookingSubmission
from specialists.postgres_tools import PostgresAgentTools

if TYPE_CHECKING:
    from storage import Storage


def handle_booking(
    request_data: dict | None,
    storage: Storage | None = None,
    *,
    postgres_tools: PostgresAgentTools | None = None,
    graph_thread_id: str | None = None,
) -> dict:
    if postgres_tools is not None:
        if not request_data:
            return {
                "agent_response": (
                    "To request a booking, provide your name, 10-digit contact number, "
                    "vehicle category, make and model, service code, issue description, "
                    "and requested start time with timezone. For a conventional vehicle, "
                    "also provide petrol or diesel."
                ),
                "execution_status": "needs_input",
            }
        try:
            proposal = postgres_tools.propose_booking(
                request_data,
                graph_thread_id=graph_thread_id,
            )
        except ValidationError:
            return {
                "agent_response": "Please provide complete and valid booking-request details.",
                "execution_status": "needs_input",
            }
        except BookingProposalConflictError:
            return {
                "agent_response": (
                    "This conversation already has a different booking proposal. "
                    "Start a new conversation to request another booking."
                ),
                "execution_status": "needs_input",
            }
        except (InvalidInputError, RecordNotFoundError):
            return {
                "agent_response": (
                    "That service is not configured for the selected vehicle category. "
                    "Please choose an active configured service."
                ),
                "execution_status": "needs_input",
            }

        if proposal.status == "PENDING_OWNER_APPROVAL":
            response = (
                "Your booking proposal was submitted for owner approval. "
                f"Proposal reference: {proposal.proposal_reference}. "
                "This is not a confirmed booking."
            )
            if proposal.proposed_slot_starts_at is not None:
                response += (
                    f" Proposed time: {proposal.proposed_slot_starts_at.isoformat()}."
                )
            if proposal.is_sample_slot:
                response += " The proposed slot is sample availability."
        else:
            response = (
                "Your booking request was recorded, but matching availability is not "
                "configured yet. No booking has been confirmed. "
                f"Request reference: {proposal.proposal_reference}."
            )
        return {
            "agent_response": response,
            "execution_status": "completed",
            "reference": proposal.proposal_reference,
            "proposal_id": (
                str(proposal.proposal_id) if proposal.proposal_id is not None else None
            ),
            "proposal_status": proposal.status,
            "proposed_slot_starts_at": (
                proposal.proposed_slot_starts_at.isoformat()
                if proposal.proposed_slot_starts_at is not None
                else None
            ),
        }

    if storage is None:
        raise TypeError("Legacy booking handling requires a storage adapter.")

    from storage import SlotUnavailableError
    from tools import get_structured_service

    try:
        booking = BookingSubmission.model_validate(request_data)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        slots = storage.get_available_slots()
        slot_details = ", ".join(
            f"{item['slot_id']} ({item['starts_at']})" for item in slots
        )
        suffix = (
            f" Configured slots: {slot_details}."
            if slot_details
            else " No appointment slots are configured."
        )
        return {
            "agent_response": f"Please correct the booking details: {details}.{suffix}",
            "execution_status": "needs_input",
            "agent": "booking",
        }

    service = get_structured_service(booking.service_id)
    if service is None or service["availability_status"] != "available":
        return {
            "agent_response": "Select a service that is configured and available.",
            "execution_status": "needs_input",
            "agent": "booking",
        }
    if service["vehicle_category"] != booking.vehicle_category:
        return {
            "agent_response": "The selected service does not match the vehicle category.",
            "execution_status": "needs_input",
            "agent": "booking",
        }

    selected_slot = next(
        (
            slot
            for slot in storage.get_available_slots()
            if slot["slot_id"] == booking.slot_id
        ),
        None,
    )
    try:
        booking_id = storage.reserve_booking(booking.model_dump())
    except SlotUnavailableError as error:
        return {
            "agent_response": str(error),
            "execution_status": "needs_input",
            "agent": "booking",
        }

    return {
        "agent_response": (
            f"Booking {booking_id} was successfully reserved for "
            f"{selected_slot['starts_at']}. "
            "This is a local demonstration schedule, not a live service-centre calendar."
        ),
        "execution_status": "completed",
        "agent": "booking",
        "booking_id": booking_id,
    }
