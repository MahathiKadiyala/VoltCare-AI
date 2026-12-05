from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from backend.schemas import OwnerAssistantActionProposal, OwnerAssistantResponse
from persistence.postgres_storage import PostgresStorage


def _format_minor_currency(minor: int, currency: str) -> str:
    amount = Decimal(minor) / Decimal(100)
    return f"{currency} {amount:,.2f}"


def _pending_bookings_reply(storage: PostgresStorage) -> OwnerAssistantResponse:
    proposals = storage.list_booking_proposals()
    pending = [p for p in proposals if p["status"] == "PENDING_OWNER_APPROVAL"]
    if not pending:
        return OwnerAssistantResponse(
            reply="There are currently 0 pending booking proposals awaiting your approval.",
            intent="pending_bookings",
        )
    lines = [f"There are {len(pending)} pending booking proposal(s):"]
    for item in pending[:5]:
        when = item["requested_start_at"].isoformat() if item.get("requested_start_at") else "No slot time"
        lines.append(
            f"- {item['reference']}: {item['customer_name']} ({item['vehicle_make']} {item['vehicle_model']}) "
            f"for {item['service_name']} ({item['service_code']}) at {when}."
        )
    if len(pending) > 5:
        lines.append(f"...and {len(pending) - 5} more in Booking proposals.")
    lines.append("Open Booking proposals to review and approve or reject.")
    return OwnerAssistantResponse(reply="\n".join(lines), intent="pending_bookings")


def _recent_enquiries_reply(storage: PostgresStorage) -> OwnerAssistantResponse:
    enquiries = storage.list_enquiries()
    if not enquiries:
        return OwnerAssistantResponse(
            reply="No customer enquiries have been recorded yet.",
            intent="recent_enquiries",
        )
    submitted = sum(1 for e in enquiries if e["status"] == "SUBMITTED")
    lines = [f"Total enquiries: {len(enquiries)} ({submitted} newly submitted). Recent entries:"]
    for item in enquiries[:5]:
        issue = (item.get("issue_description") or "No issue description").strip()
        if len(issue) > 90:
            issue = issue[:87] + "..."
        lines.append(
            f"- {item['reference']} [{item['status']}]: {item['customer_name']} "
            f"({item['vehicle_make']} {item['vehicle_model']}) — {issue}"
        )
    return OwnerAssistantResponse(reply="\n".join(lines), intent="recent_enquiries")


def _complaints_attention_reply(storage: PostgresStorage) -> OwnerAssistantResponse:
    complaints = storage.list_complaints()
    open_items = [c for c in complaints if c["status"] in ("OPEN", "ESCALATED", "IN_PROGRESS")]
    if not open_items:
        return OwnerAssistantResponse(
            reply="There are currently 0 open or escalated complaints needing attention.",
            intent="complaints_attention",
        )
    lines = [f"{len(open_items)} complaint(s) need attention:"]
    for item in open_items[:5]:
        desc = (item.get("description") or "").strip()
        if len(desc) > 90:
            desc = desc[:87] + "..."
        lines.append(
            f"- {item['reference']} [{item['status']} / {item['complaint_category']}]: "
            f"{item['customer_name']} — {desc}"
        )
    return OwnerAssistantResponse(reply="\n".join(lines), intent="complaints_attention")


def _operational_summary_reply(storage: PostgresStorage) -> OwnerAssistantResponse:
    counts = storage.dashboard_counts()
    services = storage.list_services()
    active_services = [s for s in services if s["is_active"]]
    slots = storage.list_slots()
    enabled_slots = [s for s in slots if s["is_enabled"]]
    lines = [
        "Operational summary (live database counts):",
        f"- Pending booking proposals: {counts['pending_booking_proposals']}",
        f"- Pending enquiries: {counts['pending_enquiries']}",
        f"- Pending service requests: {counts['pending_service_requests']}",
        f"- Open complaints: {counts['open_complaints']}",
        f"- Active services: {len(active_services)} of {len(services)} total",
        f"- Enabled appointment slots: {len(enabled_slots)} of {len(slots)} total",
    ]
    if counts["pending_booking_proposals"] > 0:
        lines.append("Suggestion: Review pending booking proposals first so customers receive timely confirmation.")
    elif counts["open_complaints"] > 0:
        lines.append("Suggestion: Follow up on open complaints in the Complaints section.")
    elif not enabled_slots:
        lines.append("Suggestion: Add or enable appointment slots in Appointment slots so bookings can be scheduled.")
    return OwnerAssistantResponse(reply="\n".join(lines), intent="operational_summary")


def _configure_service_reply(storage: PostgresStorage) -> OwnerAssistantResponse:
    services = storage.list_services()
    lines = [
        "To configure a new service in Services & prices:",
        "1. Choose a unique service code (e.g., EV-DIAG or CONV-AC).",
        "2. Select the vehicle category (electric or conventional).",
        "3. Enter the service name, clear description, and estimated price in minor/major units.",
        "4. Mark whether it is a sample estimate or a verified configured price.",
        f"Currently there are {len(services)} configured service(s). Use the Services & prices tab to add or edit them.",
    ]
    return OwnerAssistantResponse(reply="\n".join(lines), intent="configure_service")


def _booking_workflow_reply() -> OwnerAssistantResponse:
    return OwnerAssistantResponse(
        reply=(
            "How booking approval works:\n"
            "1. Customers submit a booking request through chat, which creates a pending proposal.\n"
            "2. Pending proposals are never shown as confirmed appointments.\n"
            "3. Open Booking proposals, review the customer, vehicle, service, and requested time.\n"
            "4. Click Approve or Reject and confirm the action in the dialog.\n"
            "5. Only after backend confirmation does an approved proposal become a confirmed booking."
        ),
        intent="booking_workflow",
    )


def _propose_booking_decision(
    storage: PostgresStorage,
    message: str,
    decision: str,
) -> OwnerAssistantResponse:
    ref_match = re.search(r"\b(BP-[A-Z0-9-]+)\b", message, re.IGNORECASE)
    proposals = storage.list_booking_proposals()
    pending = [p for p in proposals if p["status"] == "PENDING_OWNER_APPROVAL"]
    target = None
    if ref_match:
        ref = ref_match.group(1).upper()
        target = next((p for p in pending if p["reference"].upper() == ref), None)
    elif len(pending) == 1:
        target = pending[0]
    if target is None:
        return OwnerAssistantResponse(
            reply=(
                "Please specify the exact pending booking proposal reference (for example, BP-...) "
                "or review pending proposals in Booking proposals."
            ),
            intent="propose_booking_decision",
        )
    verb = "Approve" if decision == "APPROVED" else "Reject"
    return OwnerAssistantResponse(
        reply=(
            f"Prepared {verb.lower()} action for booking proposal {target['reference']} "
            f"({target['customer_name']} — {target['service_name']}). "
            "Please confirm below to execute."
        ),
        intent="propose_booking_decision",
        proposed_action=OwnerAssistantActionProposal(
            action_type=f"booking_{decision.lower()}",
            target_id=str(target["id"]),
            label=f"{verb} {target['reference']}",
            summary=(
                f"{verb} booking proposal {target['reference']} for {target['customer_name']} "
                f"({target['vehicle_make']} {target['vehicle_model']} — {target['service_name']})."
            ),
            endpoint=f"/api/owner/booking-proposals/{target['id']}/decision",
            method="POST",
            payload={"decision": decision},
        ),
    )


def handle_owner_assistant_message(
    message: str,
    storage: PostgresStorage,
) -> OwnerAssistantResponse:
    lowered = message.strip().casefold()

    if re.search(
        r"\b(address|phone|working hours|opening hours|warranty|refund|policy|"
        r"joke|poem|weather|cricket|python)\b",
        lowered,
    ):
        return OwnerAssistantResponse(
            reply="Sorry, this information is not provided.",
            intent="unavailable",
        )
    if re.search(r"\b(slots?|availability|available)\b", lowered):
        slots = storage.list_slots()
        enabled = [s for s in slots if s["is_enabled"]]
        return OwnerAssistantResponse(
            reply=f"There are {len(enabled)} enabled appointment slot(s) out of {len(slots)} total.",
            intent="availability",
        )
    if re.search(r"\bappointments?\b", lowered):
        bookings = storage.list_bookings()
        return OwnerAssistantResponse(
            reply=f"There are {len(bookings)} confirmed/scheduled appointment(s) in the database.",
            intent="appointments",
        )
    if re.search(r"^\s*(?:hello|hi|hey|good\s+(?:morning|evening)|thanks?)\b", lowered):
        return OwnerAssistantResponse(
            reply="Hello! How can I help you today?",
            intent="greeting",
        )
    if re.search(r"\bapprove\b", lowered) and re.search(r"\bhow\b|\bexplain\b|\bworkflow\b", lowered):
        return _booking_workflow_reply()
    if re.search(r"\b(approve|accept)\b", lowered) and re.search(r"\b(bp-|booking|proposal)\b", lowered):
        return _propose_booking_decision(storage, message, "APPROVED")
    if re.search(r"\b(reject|decline)\b", lowered) and re.search(r"\b(bp-|booking|proposal)\b", lowered):
        return _propose_booking_decision(storage, message, "REJECTED")
    if re.search(r"\b(pending|booking|bookings|proposal|proposals)\b", lowered):
        return _pending_bookings_reply(storage)
    if re.search(r"\b(enquir|enquiries|enquiry)\b", lowered):
        return _recent_enquiries_reply(storage)
    if re.search(r"\b(complaint|complaints|attention|escalat)\b", lowered):
        return _complaints_attention_reply(storage)
    if re.search(r"\b(summary|overview|today|operational|status|counts)\b", lowered):
        return _operational_summary_reply(storage)
    if re.search(r"\b(configure|add|create|new)\b.*\bservice\b|\bservice\b.*\bconfig", lowered):
        return _configure_service_reply(storage)
    if re.search(r"\bservices?\b", lowered):
        services = storage.list_services()
        if not services:
            return OwnerAssistantResponse(
                reply="No services are currently configured.",
                intent="list_services",
            )
        lines = [f"Configured services ({len(services)}):"]
        for s in services[:6]:
            price = _format_minor_currency(s["estimated_price_minor"], s["currency"])
            state = "Active" if s["is_active"] else "Inactive"
            lines.append(f"- {s['name']} ({s['service_code']}, {s['vehicle_category']}): {price} [{state}]")
        return OwnerAssistantResponse(reply="\n".join(lines), intent="list_services")

    return OwnerAssistantResponse(
        reply=(
            "I can help you check pending bookings, summarize recent enquiries, "
            "review complaints needing attention, view today's operational summary, "
            "or prepare a service configuration. Ask one of those or use the suggested prompts."
        ),
        intent="help",
    )
