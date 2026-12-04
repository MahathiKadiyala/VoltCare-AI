from langgraph.types import interrupt
import re

from pydantic import BaseModel, Field, ValidationError, field_validator

from tools import (
    SERVICE_CATALOGUE,
    get_service_price,
    get_services,
    save_service_request,
    search_faq,
)


class AgentServiceRequest(BaseModel):
    customer_name: str = Field(min_length=2)
    contact_number: str = Field(min_length=10, max_length=10)
    vehicle_model: str = Field(min_length=2)
    service_type: str = Field(min_length=2)
    preferred_date: str = Field(min_length=2)
    issue_description: str = Field(min_length=2)

    @field_validator("contact_number")
    @classmethod
    def validate_contact_number(cls, value):
        if not re.fullmatch(r"\d{10}", value):
            raise ValueError("contact number must contain exactly 10 digits")
        return value

    @field_validator(
        "customer_name",
        "vehicle_model",
        "service_type",
        "preferred_date",
        "issue_description",
    )
    @classmethod
    def validate_required_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("field is required")
        return value


def marketing_agent(state):
    message = state["message"]
    print("[Agent] Marketing Agent is drafting the post...")
    post = (
        "Keep your EV ready for every journey. "
        "VoltCare AI provides EV service support and battery-check "
        "booking assistance. Contact the service centre for current "
        "availability and an exact quote. "
        "Draft only - this post has not been published."
    )
    return {
        "post": post,
        "reply": post,
        "done": True,
    }


def sales_support_agent(state):
    message = state["message"].strip()
    lowered = message.lower()
    print("[Agent] Sales & Support Agent is processing the enquiry...")

    if "price" in lowered or "cost" in lowered:
        for service in SERVICE_CATALOGUE:
            if service in lowered:
                return {
                    "reply": "Sample estimate: " + get_service_price(service),
                    "done": True,
                }
        services = ", ".join(SERVICE_CATALOGUE.keys())
        return {
            "reply": (
                "Available sample services are "
                f"{services}. Please specify one for an estimated price."
            ),
            "done": True,
        }

    looks_like_request = any(
        marker in lowered
        for marker in (
            "my name is",
            "name is",
            "contact number",
            "i need",
            "vehicle ",
        )
    )

    if not looks_like_request and (
        "battery" in lowered
        or "charging" in lowered
        or "range" in lowered
        or "maintenance" in lowered
    ):
        faq = search_faq(lowered)
        if not faq.startswith("Sorry"):
            return {"reply": faq, "done": True}

    request_fields = {}
    name_match = re.search(r"\b(?:name is|i am)\s+([A-Za-z]+(?:\s+[A-Za-z]+){0,2})", message, re.I)
    phone_match = re.search(r"\b(?:contact number\s*)?(\d{10})\b", message)
    vehicle_match = re.search(
        r"\bvehicle\s+([A-Za-z0-9]+(?:\s+[A-Za-z0-9]+){0,3})",
        message,
        re.I,
    )

    service_type = ""
    for known_service in SERVICE_CATALOGUE:
        if known_service in lowered:
            service_type = known_service
            break

    date_match = re.search(r"\bon\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", message, re.I)
    issue_match = re.search(
        r"\bbecause\s+(.+?)(?:\.|$)",
        message,
        re.I,
    )
    issue_description = (
        issue_match.group(1).strip()
        if issue_match
        else ""
    )

    request_fields = {
        "customer_name": name_match.group(1).strip() if name_match else "",
        "contact_number": phone_match.group(1).strip() if phone_match else "",
        "vehicle_model": vehicle_match.group(1).strip() if vehicle_match else "",
        "service_type": service_type,
        "preferred_date": date_match.group(1).strip() if date_match else "",
        "issue_description": issue_description,
    }

    if any(request_fields.values()):
        missing = [
            key.replace("_", " ")
            for key, value in request_fields.items()
            if not value
        ]
        if missing:
            return {
                "reply": (
                    "Please provide the missing information: "
                    + ", ".join(missing)
                    + "."
                ),
                "service_request": request_fields,
                "done": True,
            }

        try:
            validated_request = AgentServiceRequest(**request_fields)
        except ValidationError as error:
            messages = "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in error.errors()
            )
            return {
                "reply": f"Service request validation failed: {messages}",
                "service_request": request_fields,
                "done": True,
            }

        if validated_request.service_type not in SERVICE_CATALOGUE:
            return {
                "reply": (
                    "Unsupported service. Available services: "
                    + ", ".join(SERVICE_CATALOGUE.keys())
                    + "."
                ),
                "service_request": request_fields,
                "done": True,
            }

        request_fields = validated_request.model_dump()
        request_fields["estimated_cost"] = SERVICE_CATALOGUE[service_type]
        request_fields["status"] = "PENDING_APPROVAL"
        return {
            "service_request": request_fields,
            "reply": "Complete service request prepared for owner approval.",
            "done": False,
        }

    return {
        "reply": (
            "I can help with EV FAQs, available services, sample estimates, "
            "and complete service requests. Available services: "
            + ", ".join(get_services().keys())
            + "."
        ),
        "done": True,
    }


def owner_approval_agent(state):
    request = state["service_request"]
    print("[Agent] Owner Approval Agent is waiting for approval...")
    answer = interrupt(
        {
            "message": "Owner approval is required.",
            "request": request,
        }
    )
    approved = str(answer).strip().lower() in ("yes", "y")
    return {"approved": approved}


def operations_agent(state):
    if state.get("approved") is not True:
        print("[Agent] Operations blocked: owner approval is missing or false.")
        return {
            "reply": "Service request was not processed because owner approval was not granted.",
            "done": False,
        }

    print("[Agent] Operations Agent is processing the approved request...")
    request = dict(state["service_request"])
    request["approved"] = True
    request["status"] = "OWNER_APPROVED"
    saved = save_service_request(request, approved=True)
    if not saved:
        return {
            "reply": "Service request could not be saved: owner approval validation failed.",
            "done": False,
        }

    invoice = (
        f"Service request submitted: {request['customer_name']} - "
        f"{request['vehicle_model']} - {request['service_type']} "
        f"(sample estimate: Rs. {request['estimated_cost']}). "
        "This is not a confirmed appointment."
    )
    return {
        "invoice": invoice,
        "reply": (
            "Approved and submitted for service-centre confirmation. "
            "The service centre must verify an available appointment slot."
        ),
        "done": True,
    }


def decline_agent(state):
    print("[Agent] Decline Agent is handling the rejection...")
    return {
        "reply": (
            "The service request was declined by the owner. "
            "It was not saved, and no invoice was generated."
        ),
        "done": True,
    }
