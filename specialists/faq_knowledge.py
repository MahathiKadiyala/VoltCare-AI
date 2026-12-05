from __future__ import annotations

import re
from decimal import Decimal

from backend.schemas import PublicServiceResponse

_UNSUPPORTED_POLICY_TERMS = {
    "address",
    "cancel",
    "cancellation",
    "center",
    "centre",
    "contact",
    "email",
    "hours",
    "home",
    "doorstep",
    "pickup",
    "location",
    "open",
    "opening",
    "phone",
    "policy",
    "policies",
    "refund",
    "roadside",
    "warranty",
    "payment",
    "discounts",
    "emergency",
}
_SERVICE_TERMS = {
    "charge",
    "charges",
    "cost",
    "maintenance",
    "price",
    "prices",
    "pricing",
    "service",
    "services",
    "servicing",
}
_ASSISTANT_TERMS = {"assistant", "help", "support", "voltcare"}
_BOOKING_TERMS = {"appointment", "book", "booking", "confirmed", "proposal"}
_WEBSITE_PURPOSE_PHRASES = (
    "what is the use of this website",
    "what is voltcare",
    "what can i do here",
    "how does this website help",
    "how can you help",
    "can you help me",
    "purpose of this application",
    "purpose of this website",
    "use of this website",
    "about voltcare",
    "i need help with my car",
    "i need help with my vehicle",
)
_WEBSITE_PURPOSE_ANSWER = (
    "VoltCare AI is an AI-powered vehicle service assistance platform for "
    "conventional vehicles and electric vehicles.\n\n"
    "You can:\n"
    "1. Explore available vehicle services.\n"
    "2. Ask questions about vehicle maintenance and configured services.\n"
    "3. Submit vehicle service enquiries.\n"
    "4. Request service appointments (appointment requests may require owner approval).\n"
    "5. Raise complaints and check their status where tracking is configured."
)
_ASSISTANT_FACT = (
    "The assistant routes requests to the appropriate specialist and asks for "
    "missing details. Service and enquiry records use configured business data; "
    "booking requests remain proposals until an owner approves them."
)
_BOOKING_FACT = (
    "A booking request is a proposal, not a confirmed appointment. "
    "The owner must approve it, and the requested time must match configured availability."
)
_UNKNOWN_ANSWER = (
    "I don't have verified information for that question. "
    "Business policies, hours, and contact details are unavailable unless explicitly configured."
)


def answer_configured_faq(
    query: str,
    services: list[PublicServiceResponse],
) -> str:
    """Answer only from verified application behavior and active service records."""
    lowered = query.casefold()
    if any(phrase in lowered for phrase in _WEBSITE_PURPOSE_PHRASES):
        return _WEBSITE_PURPOSE_ANSWER
    words = set(re.findall(r"[a-z0-9]+", lowered))
    if words & _UNSUPPORTED_POLICY_TERMS:
        return _UNKNOWN_ANSWER
    if words & _BOOKING_TERMS:
        return _BOOKING_FACT
    if words & _ASSISTANT_TERMS:
        return _ASSISTANT_FACT
    if not words & _SERVICE_TERMS:
        service_words = {
            word
            for service in services
            for word in re.findall(
                r"[a-z0-9]+",
                f"{service.name} {service.service_code} {service.description}".casefold(),
            )
        }
        matched_services = [
            service
            for service in services
            if words
            & set(
                re.findall(
                    r"[a-z0-9]+",
                    f"{service.name} {service.service_code} {service.description}".casefold(),
                )
            )
        ]
        if matched_services:
            services = matched_services
        elif not words & service_words:
            return _UNKNOWN_ANSWER
    if not services:
        return "No active services are configured, so I can't provide verified service details."

    listings = []
    for service in services:
        price = Decimal(service.estimated_price_minor) / Decimal(100)
        estimate_label = (
            "sample estimate, not a verified quotation"
            if service.is_sample
            else "configured estimate"
        )
        listings.append(
            f"{service.name} ({service.service_code}, {service.vehicle_category}): "
            f"{service.description} Price: {service.currency} {price:,.2f} "
            f"({estimate_label})."
        )
    return "Configured active services: " + " ".join(listings)
