from decimal import Decimal

from pydantic import ValidationError

from specialists.contracts import ServiceQuery
from specialists.postgres_tools import PostgresAgentTools


def handle_service(
    message: str,
    request_data: dict | None = None,
    *,
    postgres_tools: PostgresAgentTools | None = None,
) -> dict:
    if postgres_tools is not None:
        try:
            query = ServiceQuery.model_validate(request_data or {})
        except ValidationError:
            return {
                "agent_response": "Please provide a valid service code or vehicle category.",
                "execution_status": "needs_input",
            }

        services = postgres_tools.list_configured_services(query)
        if query.service_code is None and query.vehicle_category is None:
            lowered_message = message.lower()
            matches = [
                service
                for service in services
                if service.service_code.lower() in lowered_message
                or service.name.lower() in lowered_message
            ]
            if matches:
                services = matches
            elif not any(
                term in lowered_message
                for term in ("service", "services", "maintenance", "price", "cost")
            ):
                return {
                    "agent_response": (
                        "Please specify a configured service or vehicle category "
                        "so I can check the current catalogue."
                    ),
                    "execution_status": "needs_input",
                }

        if not services:
            return {
                "agent_response": "No active services are configured for that selection.",
                "execution_status": "completed",
            }

        listings = []
        for service in services:
            amount = Decimal(service.estimated_price_minor) / Decimal(100)
            price_label = (
                "sample estimate; not a verified quotation"
                if service.is_sample
                else "configured estimate"
            )
            listings.append(
                f"{service.name} ({service.service_code}) — {service.vehicle_category.capitalize()} vehicle · "
                f"{service.description} Price: {service.currency} {amount:,.2f} "
                f"({price_label})."
            )
        return {
            "agent_response": "Configured active services:\n" + "\n".join(
                f"- {item}" for item in listings
            ),
            "execution_status": "completed",
        }

    from tools import get_structured_service, get_structured_services

    request_data = request_data or {}
    service_id = request_data.get("service_id", "").strip()
    category = request_data.get("vehicle_category")

    if service_id:
        service = get_structured_service(service_id)
        if service is None:
            return {
                "agent_response": "That service is not in the configured catalogue.",
                "execution_status": "needs_input",
                "agent": "service",
            }
        if category and service["vehicle_category"] != category:
            return {
                "agent_response": "That service does not match the selected vehicle category.",
                "execution_status": "needs_input",
                "agent": "service",
            }
        if service["availability_status"] != "available":
            return {
                "agent_response": "That service is not currently listed as available.",
                "execution_status": "completed",
                "agent": "service",
            }
        return {
            "agent_response": (
                f"{service['service_name']}: {service['description']} "
                f"Sample estimate: Rs. {service['estimated_price']}. "
                "This is demonstration data, not a verified quotation."
            ),
            "execution_status": "completed",
            "agent": "service",
            "service": service,
        }

    category_services = get_structured_services(category)
    matching = [
        service
        for service in category_services
        if service["service_name"].lower() in message.lower()
        or service["service_id"].lower() in message.lower()
    ]
    services = matching or category_services
    if not services:
        return {
            "agent_response": "No services are configured for that vehicle category.",
            "execution_status": "completed",
            "agent": "service",
        }

    listings = [
        f"{item['service_name']} (sample estimate Rs. {item['estimated_price']})"
        for item in services
    ]
    return {
        "agent_response": (
            "Configured sample services: "
            + "; ".join(listings)
            + ". Estimates are demonstration data, not verified quotations."
        ),
        "execution_status": "completed",
        "agent": "service",
        "services": services,
    }
