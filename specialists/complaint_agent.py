from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from specialists.postgres_tools import PostgresAgentTools
from specialists.models import ComplaintSubmission

if TYPE_CHECKING:
    from storage import Storage


def handle_complaint(
    request_data: dict | None,
    storage: Storage | None = None,
    *,
    postgres_tools: PostgresAgentTools | None = None,
) -> dict:
    if postgres_tools is not None:
        if not request_data:
            return {
                "agent_response": (
                    "To record a complaint, provide your name, 10-digit contact number, "
                    "vehicle category, make and model, complaint category, and description. "
                    "For a conventional vehicle, also provide petrol or diesel."
                ),
                "execution_status": "needs_input",
            }
        try:
            result = postgres_tools.create_complaint(request_data)
        except ValidationError:
            return {
                "agent_response": "Please provide complete and valid complaint details.",
                "execution_status": "needs_input",
            }
        return {
            "agent_response": (
                f"Your complaint was recorded for owner review. "
                f"Reference: {result.reference}. Status: {result.status}."
            ),
            "execution_status": "completed",
            "reference": result.reference,
        }

    if storage is None:
        raise TypeError("Legacy complaint handling requires a storage adapter.")

    try:
        complaint = ComplaintSubmission.model_validate(request_data)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        return {
            "agent_response": f"Please correct the complaint details: {details}",
            "execution_status": "needs_input",
            "agent": "complaint",
        }

    complaint_id = storage.save_complaint(complaint.model_dump())
    status_text = (
        "recorded and marked for service-manager escalation"
        if complaint.escalate_to_manager
        else "recorded for service-centre review"
    )
    return {
        "agent_response": (
            f"Complaint {complaint_id} was {status_text}. "
            "Recording it does not mean the issue is resolved or that a manager has been notified."
        ),
        "execution_status": "completed",
        "agent": "complaint",
        "complaint_id": complaint_id,
    }
