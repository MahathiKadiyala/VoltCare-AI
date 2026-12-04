from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import ValidationError

from persistence.postgres_storage import InvalidInputError, RecordNotFoundError
from specialists.models import EnquirySubmission
from specialists.postgres_tools import PostgresAgentTools

if TYPE_CHECKING:
    from storage import Storage


def handle_enquiry(
    request_data: dict | None,
    storage: Storage | None = None,
    *,
    postgres_tools: PostgresAgentTools | None = None,
) -> dict:
    if postgres_tools is not None:
        if not request_data:
            return {
                "agent_response": (
                    "To submit an enquiry, provide your name, 10-digit contact number, "
                    "vehicle category, make and model, service code, and issue description. "
                    "For a conventional vehicle, also provide petrol or diesel."
                ),
                "execution_status": "needs_input",
            }
        try:
            result = postgres_tools.create_enquiry(request_data)
        except ValidationError:
            return {
                "agent_response": "Please provide complete and valid enquiry details.",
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

        amount = Decimal(result.estimated_price_minor) / Decimal(100)
        estimate_text = (
            f" The configured estimate is {result.currency} {amount:,.2f}"
            + (" and is sample data." if result.estimate_is_sample else ".")
        )
        return {
            "agent_response": (
                f"Your enquiry was recorded for review. Reference: {result.reference}."
                f"{estimate_text}"
            ),
            "execution_status": "completed",
            "reference": result.reference,
        }

    if storage is None:
        raise TypeError("Legacy enquiry handling requires a storage adapter.")

    from tools import get_structured_service

    try:
        enquiry = EnquirySubmission.model_validate(request_data)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        return {
            "agent_response": f"Please correct the enquiry details: {details}",
            "execution_status": "needs_input",
            "agent": "enquiry",
        }

    service = get_structured_service(enquiry.service_id)
    if service is None or service["availability_status"] != "available":
        return {
            "agent_response": "Select a service that is configured and available.",
            "execution_status": "needs_input",
            "agent": "enquiry",
        }
    if service["vehicle_category"] != enquiry.vehicle_category:
        return {
            "agent_response": "The selected service does not match the vehicle category.",
            "execution_status": "needs_input",
            "agent": "enquiry",
        }

    enquiry_id = storage.save_enquiry(enquiry.model_dump())
    return {
        "agent_response": (
            "Your enquiry was recorded. Reference: "
            f"{enquiry_id}. The service centre will follow up."
        ),
        "execution_status": "completed",
        "agent": "enquiry",
        "enquiry_id": enquiry_id,
    }
