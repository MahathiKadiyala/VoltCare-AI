from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from backend.schemas import (
    BookingRequestCreate,
    ComplaintCreate,
    EnquiryCreate,
    extract_meaningful_complaint_description,
)
from specialists.contracts import Intent

_DRAFT_FIELDS = {
    "vehicle_category",
    "fuel_type",
    "make",
    "model",
    "service_code",
    "issue_description",
    "requested_start_at",
    "requested_end_at",
    "preferred_date",
    "preferred_time",
    "timezone",
    "category",
    "description",
    "workflow",
}
_INTAKE_LABELS = {
    "make": ("vehicle make", "make"),
    "model": ("vehicle model", "model"),
    "vehicle_category": ("vehicle type", "vehicle category"),
    "fuel_type": ("fuel type",),
    "service": ("service name", "service"),
    "issue_description": ("service description", "issue description"),
    "preferred_date": ("preferred date", "appointment date"),
    "preferred_time": ("preferred time", "appointment time"),
    "timezone": ("timezone", "time zone"),
    "customer_name": ("customer name",),
    "contact_number": ("contact number", "phone number"),
    "category": ("complaint category", "category"),
    "description": ("complaint description", "description"),
}
_WORKFLOW_INTENTS: dict[str, Intent] = {
    "booking": "booking",
    "enquiry": "enquiry",
    "complaint": "complaint",
}
_DATE_TIME_PATTERN = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"
    r"(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})\b"
)
_PHONE_PATTERN = re.compile(r"(?<!\d)(\d{10})(?!\d)")
_NAME_PATTERN = re.compile(
    r"\bmy name is\s+([A-Za-z][A-Za-z'-]*)"
    r"(?:\s+(?!and\b|contact\b|phone\b|number\b|email\b)[A-Za-z][A-Za-z'-]*)?",
    re.IGNORECASE,
)
_VEHICLE_PATTERN = re.compile(
    r"\b(?:i have|my vehicle is|i drive|i own|it is)\s+(?:a\s+|an\s+)?"
    r"([A-Za-z][A-Za-z0-9-]*)\s+([A-Za-z][A-Za-z0-9-]*)"
    r"(?:\s+(EV))?\b",
    re.IGNORECASE,
)


class CustomerChatContext(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    requested_intent: Intent | None = None
    customer_name: str | None = Field(default=None, min_length=2, max_length=100)
    contact_number: str | None = Field(default=None, pattern=r"^\d{10}$")
    contact_email: str | None = Field(default=None, max_length=254)
    vehicle_category: Literal["conventional", "electric"] | None = None
    fuel_type: Literal["petrol", "diesel"] | None = None
    make: str | None = Field(default=None, min_length=1, max_length=80)
    model: str | None = Field(default=None, min_length=1, max_length=80)
    service_code: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    issue_description: str | None = Field(default=None, min_length=5, max_length=2000)
    requested_start_at: datetime | None = None
    requested_end_at: datetime | None = None
    category: Literal[
        "SERVICE_QUALITY", "BILLING", "STAFF", "VEHICLE_ISSUE", "OTHER"
    ] | None = None
    description: str | None = Field(default=None, min_length=5, max_length=4000)

    @field_validator("contact_email")
    @classmethod
    def validate_contact_email(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is None:
            raise ValueError("Enter a valid contact email address.")
        return value

    @field_validator("requested_start_at", "requested_end_at")
    @classmethod
    def require_aware_dates(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Appointment times must include a timezone.")
        return value

    @field_validator("requested_end_at")
    @classmethod
    def validate_end_not_before_start(
        cls,
        value: datetime | None,
        info: Any,
    ) -> datetime | None:
        start = info.data.get("requested_start_at")
        if value is not None and start is not None and value < start:
            raise ValueError("requested_end_at must be after requested_start_at.")
        return value


class PublicChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None
    context: CustomerChatContext | None = None

    @field_validator("conversation_id")
    @classmethod
    def require_uuid4(cls, value: UUID | None) -> UUID | None:
        if value is not None and value.version != 4:
            raise ValueError("conversation_id must be a UUIDv4.")
        return value


class PublicChatResponse(BaseModel):
    conversation_id: UUID
    conversation_token: str | None
    assistant_response: str
    agent_name: Literal["faq", "service", "enquiry", "booking", "complaint"] | None
    requires_more_information: bool
    booking_awaiting_owner_approval: bool
    proposal_reference: str | None
    status: Literal[
        "completed", "needs_input", "awaiting_owner_approval", "unavailable"
    ]


@dataclass(frozen=True)
class PreparedCustomerTurn:
    request: dict[str, Any]
    chat_draft: dict[str, str]
    intake_response: str | None = None


def _redact_contact_details(value: str) -> str:
    value = _PHONE_PATTERN.sub("[REDACTED PHONE]", value)
    value = re.sub(
        r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        "[REDACTED EMAIL]",
        value,
    )
    return _NAME_PATTERN.sub("My name is [REDACTED NAME]", value)


_GENERIC_ENQUIRY_PHRASES = frozenset(
    {
        "enquiry",
        "an enquiry",
        "i have an enquiry",
        "i have an enquiry about vehicle service",
        "i want to make an enquiry",
        "i need an enquiry",
        "i need an enquiry for my vehicle service",
        "i want to enquire about a repair",
        "make an enquiry",
        "submit an enquiry",
        "i want someone to inspect it",
        "can someone inspect my vehicle",
    }
)


def _enquiry_description(message: str) -> str | None:
    labels = _labeled_values(message)
    if labels.get("issue_description"):
        return _redact_contact_details(labels["issue_description"])[:2000]

    match = re.search(
        r"\b(?:issue|problem|concern|enquiry)\s+(?:is|about|regarding)\s*[:,-]?\s*(.+)",
        message,
        re.IGNORECASE,
    )
    if match is not None and len(match.group(1).strip()) >= 5:
        candidate = match.group(1).strip()
        if candidate.casefold().strip(".!? ") not in _GENERIC_ENQUIRY_PHRASES:
            return _redact_contact_details(candidate)[:2000]

    candidate = _strip_labeled_lines(message)
    candidate = _NAME_PATTERN.sub(" ", candidate)
    candidate = re.sub(
        r"\b(?:my\s+)?(?:contact|phone|mobile)(?:\s+number)?\s*(?:is|:)?\s*\d{10}\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = _PHONE_PATTERN.sub(" ", candidate)
    candidate = _VEHICLE_PATTERN.sub(" ", candidate)
    candidate = re.sub(r"\s+", " ", candidate).lstrip(" \t\r\n.,;:-").rstrip(" \t\r\n,;:-")
    if len(candidate) < 5 or candidate.casefold().strip(".!? ") in _GENERIC_ENQUIRY_PHRASES:
        return None
    return _redact_contact_details(candidate)[:2000]


def _strip_labeled_lines(message: str) -> str:
    all_labels = "|".join(
        re.escape(label)
        for labels in _INTAKE_LABELS.values()
        for label in labels
    )
    return re.sub(
        rf"^\s*(?:[-*]\s*)?(?:{all_labels})\s*:.*$",
        "",
        message,
        flags=re.IGNORECASE | re.MULTILINE,
    )


def _normalize_complaint_category(value: str) -> str | None:
    normalized = re.sub(r"[\s-]+", "_", value.strip().upper())
    aliases = {
        "SERVICE_QUALITY": "SERVICE_QUALITY",
        "SERVICE": "SERVICE_QUALITY",
        "BILLING": "BILLING",
        "INVOICE": "BILLING",
        "STAFF": "STAFF",
        "EMPLOYEE": "STAFF",
        "VEHICLE_ISSUE": "VEHICLE_ISSUE",
        "VEHICLE": "VEHICLE_ISSUE",
        "OTHER": "OTHER",
    }
    return aliases.get(normalized)


def _infer_complaint_category(message: str, labels: dict[str, str]) -> str | None:
    if labels.get("category"):
        normalized = _normalize_complaint_category(labels["category"])
        if normalized is not None:
            return normalized

    body = _strip_labeled_lines(message).casefold()
    if re.search(
        r"\b(service_quality|service quality|poor service|repair quality|workmanship)\b",
        body,
    ):
        return "SERVICE_QUALITY"
    if re.search(
        r"\b(billing|invoice|overcharge[ds]?|double[- ]charged?|refund)\b",
        body,
    ):
        return "BILLING"
    if re.search(r"\b(staff|employee|technician|receptionist|rude)\b", body):
        return "STAFF"
    if re.search(
        r"\b(vehicle_issue|vehicle issue|brake[sd]?|battery|charging|engine|motor)\b",
        body,
    ):
        return "VEHICLE_ISSUE"
    if re.search(r"\b(?:complaint\s+)?category\s*(?:is|:)\s*other\b", body):
        return "OTHER"
    return None


def _append_complaint_description(
    existing: str | None,
    addition: str,
) -> str:
    if not existing:
        return addition[:4000]
    if addition.casefold() in existing.casefold():
        return existing[:4000]
    if existing.casefold() in addition.casefold():
        return addition[:4000]
    separator = " " if existing.endswith((".", "!", "?")) else ". "
    return f"{existing}{separator}{addition}"[:4000]


def _complaint_description(message: str) -> str | None:
    labels = _labeled_values(message)
    if labels.get("description"):
        cleaned = extract_meaningful_complaint_description(labels["description"])
        if cleaned is None:
            return None
        return _redact_contact_details(cleaned)[:4000]

    candidate = _strip_labeled_lines(message)
    candidate = _NAME_PATTERN.sub(" ", candidate)
    candidate = re.sub(
        r"\b(?:my\s+)?(?:contact|phone|mobile)(?:\s+number)?\s*(?:is|:)?\s*\d{10}\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = _PHONE_PATTERN.sub(" ", candidate)
    candidate = re.sub(
        r"\b(?:my\s+)?email(?:\s+address)?\s*(?:is|:)?\s*[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", " ", candidate)
    candidate = re.sub(
        r"\b(?:i have|my vehicle is|i drive|i own)\s+(?:a\s+)?"
        r"[A-Za-z][A-Za-z0-9-]*\s+[A-Za-z][A-Za-z0-9-]*"
        r"(?:\s+(?:EV|petrol|diesel|conventional|electric))?\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = re.sub(
        r"\b(?:it\s+is\s+)?(?:a\s+|an\s+)?(?:conventional|electric)\s+"
        r"(?:petrol|diesel|vehicle|car)\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = re.sub(
        r"\b(?:complaint\s+)?category\s*(?:is|:)\s*"
        r"(?:SERVICE_QUALITY|BILLING|STAFF|VEHICLE_ISSUE|OTHER|"
        r"service\s+quality|vehicle\s+issue|billing|staff|other)\b",
        " ",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = re.sub(
        r"^(?:\s*(?:and|with|also)?\s*[,.;:-]+\s*)+",
        "",
        candidate,
        flags=re.IGNORECASE,
    ).strip()
    if candidate.casefold().strip(".!? ") in {
        "petrol",
        "diesel",
        "conventional",
        "electric",
        "ev",
    }:
        return None
    cleaned = extract_meaningful_complaint_description(candidate)
    if cleaned is None:
        return None
    return _redact_contact_details(cleaned)[:4000]


def _explicit_date_time(message: str) -> str | None:
    match = _DATE_TIME_PATTERN.search(message)
    if match is None:
        naive_match = re.search(r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?)\b", message)
        if naive_match is None:
            return None
        raw_value = naive_match.group(1).replace(" ", "T")
        try:
            parsed = datetime.fromisoformat(raw_value).replace(
                tzinfo=datetime.now().astimezone().tzinfo or dt_timezone.utc
            )
        except ValueError:
            return None
        return parsed.isoformat()
    raw_value = match.group().replace(" ", "T").replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw_value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(
            tzinfo=datetime.now().astimezone().tzinfo or dt_timezone.utc
        )
    return parsed.isoformat()


def _labeled_values(message: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for field, labels in _INTAKE_LABELS.items():
        label_pattern = "|".join(re.escape(label) for label in labels)
        match = re.search(
            rf"^\s*(?:[-*]\s*)?(?:{label_pattern})\s*:\s*(.*?)\s*$",
            message,
            re.IGNORECASE | re.MULTILINE,
        )
        if match is not None and match.group(1).strip():
            values[field] = match.group(1).strip()
    return values


def _parse_labeled_datetime(
    date_value: str | None,
    time_value: str | None,
    timezone_value: str | None,
) -> datetime | None:
    if not date_value or not time_value:
        return None

    parsed_date = None
    for date_format in (
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ):
        try:
            parsed_date = datetime.strptime(date_value, date_format).date()
            break
        except ValueError:
            continue
    if parsed_date is None:
        return None

    parsed_time = None
    for time_format in ("%I:%M %p", "%I:%M%p", "%H:%M", "%H:%M:%S"):
        try:
            parsed_time = datetime.strptime(time_value.upper(), time_format).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        return None

    offset = None
    if timezone_value:
        zone_match = re.search(
            r"\b(?:[A-Za-z0-9_+-]+/)+[A-Za-z0-9_+-]+\b",
            timezone_value,
        )
        offset_match = re.search(
            r"\bUTC\s*([+-])(\d{2}):?(\d{2})\b",
            timezone_value,
            re.IGNORECASE,
        )
        if offset_match is not None:
            hours, minutes = int(offset_match.group(2)), int(offset_match.group(3))
            if hours > 14 or minutes > 59 or (hours == 14 and minutes != 0):
                return None
            delta = timedelta(hours=hours, minutes=minutes)
            offset = delta if offset_match.group(1) == "+" else -delta

        if zone_match is not None:
            try:
                zone = ZoneInfo(zone_match.group())
            except ZoneInfoNotFoundError:
                return None
        elif offset is not None:
            zone = dt_timezone(offset)
        else:
            zone = datetime.now().astimezone().tzinfo or dt_timezone.utc
    else:
        zone = datetime.now().astimezone().tzinfo or dt_timezone.utc

    result = datetime.combine(parsed_date, parsed_time).replace(tzinfo=zone)
    if offset is not None and result.utcoffset() != offset:
        return None
    return result


def _service_code_from_message(
    message: str,
    tools: Any,
    *,
    service_label: str | None = None,
    vehicle_category: str | None = None,
) -> str | None:
    lowered = message.casefold()
    services = tools.list_configured_services()
    if vehicle_category is not None:
        services = [
            service
            for service in services
            if service.vehicle_category == vehicle_category
        ]
    matches = [
        service.service_code
        for service in services
        if service.service_code.casefold() in lowered
        or service.name.casefold() in lowered
    ]
    if len(matches) == 1:
        return matches[0]
    if matches or not service_label:
        return None

    label_terms = set(re.findall(r"[a-z0-9]+", service_label.casefold()))
    matching_services = [
        service.service_code
        for service in services
        if set(re.findall(r"[a-z0-9]+", service.name.casefold())).issubset(label_terms)
    ]
    return matching_services[0] if len(matching_services) == 1 else None


def _merge_draft(
    message: str,
    customer_context: CustomerChatContext | None,
    previous: dict[str, str],
    tools: Any,
) -> tuple[dict[str, str], dict[str, str]]:
    draft = {key: value for key, value in previous.items() if key in _DRAFT_FIELDS}
    labels = _labeled_values(message)
    context = (
        customer_context.model_dump(exclude_none=True)
        if customer_context is not None
        else {}
    )
    sensitive = {
        key: str(context[key])
        for key in ("customer_name", "contact_number", "contact_email")
        if context.get(key) is not None
    }

    for key in _DRAFT_FIELDS - {"workflow"}:
        value = context.get(key)
        if value is not None:
            normalized = value.isoformat() if isinstance(value, datetime) else str(value)
            if key == "description":
                cleaned_description = extract_meaningful_complaint_description(normalized)
                if cleaned_description is None:
                    continue
                normalized = _redact_contact_details(cleaned_description)[:4000]
            elif key == "issue_description":
                normalized = _redact_contact_details(normalized)
            draft[key] = normalized

    for key in ("make", "model", "issue_description"):
        if labels.get(key):
            value = labels[key]
            draft[key] = (
                _redact_contact_details(value)
                if key == "issue_description"
                else value
            )

    if labels.get("description"):
        cleaned_label_desc = extract_meaningful_complaint_description(labels["description"])
        if cleaned_label_desc is not None:
            draft["description"] = _append_complaint_description(
                draft.get("description"),
                _redact_contact_details(cleaned_label_desc),
            )

    if labels.get("category"):
        normalized_category = _normalize_complaint_category(labels["category"])
        if normalized_category is not None:
            draft["category"] = normalized_category

    vehicle_category = labels.get("vehicle_category", "").casefold()
    if vehicle_category in {"electric", "electric vehicle", "ev"}:
        draft["vehicle_category"] = "electric"
    elif vehicle_category in {
        "conventional",
        "conventional vehicle",
        "petrol",
        "diesel",
        "ice",
    }:
        draft["vehicle_category"] = "conventional"

    fuel_type = labels.get("fuel_type", "").casefold()
    if fuel_type in {"petrol", "diesel"}:
        draft["fuel_type"] = fuel_type

    for key in ("preferred_date", "preferred_time", "timezone"):
        if labels.get(key):
            draft[key] = labels[key]

    labeled_start_at = _parse_labeled_datetime(
        draft.get("preferred_date"),
        draft.get("preferred_time"),
        draft.get("timezone"),
    )
    if labeled_start_at is not None:
        draft["requested_start_at"] = labeled_start_at.isoformat()

    vehicle_match = _VEHICLE_PATTERN.search(message)
    if vehicle_match is not None:
        draft.setdefault("make", vehicle_match.group(1))
        draft.setdefault("model", vehicle_match.group(2))
        if vehicle_match.group(3) or re.search(r"\belectric\b", message, re.IGNORECASE):
            draft["vehicle_category"] = "electric"

    lowered_body = _strip_labeled_lines(message).casefold()
    if draft.get("vehicle_category") is None:
        has_petrol = re.search(r"\bpetrol\b", lowered_body) is not None
        has_diesel = re.search(r"\bdiesel\b", lowered_body) is not None
        has_conventional = re.search(r"\bconventional\b", lowered_body) is not None
        has_electric = re.search(r"\b(electric|ev)\b", lowered_body) is not None
        if (has_conventional or has_petrol or has_diesel) and not has_electric:
            draft["vehicle_category"] = "conventional"
        elif has_electric and not (has_conventional or has_petrol or has_diesel):
            draft["vehicle_category"] = "electric"

    if draft.get("vehicle_category") == "conventional" and draft.get("fuel_type") is None:
        has_petrol = re.search(r"\bpetrol\b", lowered_body) is not None
        has_diesel = re.search(r"\bdiesel\b", lowered_body) is not None
        if has_petrol and not has_diesel:
            draft["fuel_type"] = "petrol"
        elif has_diesel and not has_petrol:
            draft["fuel_type"] = "diesel"
    elif draft.get("vehicle_category") == "electric":
        draft.pop("fuel_type", None)

    service_code = _service_code_from_message(
        message,
        tools,
        service_label=labels.get("service"),
        vehicle_category=draft.get("vehicle_category"),
    )
    if service_code is not None:
        draft["service_code"] = service_code

    start_at = _explicit_date_time(message)
    if start_at is not None:
        draft["requested_start_at"] = start_at

    name_match = _NAME_PATTERN.search(message)
    if labels.get("customer_name"):
        sensitive["customer_name"] = labels["customer_name"]
    elif "customer_name" not in sensitive and name_match is not None:
        sensitive["customer_name"] = name_match.group(1).strip()
    phone_match = _PHONE_PATTERN.search(message)
    if labels.get("contact_number"):
        sensitive["contact_number"] = labels["contact_number"]
    elif "contact_number" not in sensitive and phone_match is not None:
        sensitive["contact_number"] = phone_match.group(1)
    email_match = re.search(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", message)
    if "contact_email" not in sensitive and email_match is not None:
        sensitive["contact_email"] = email_match.group()
    return draft, sensitive


_GREETING_PATTERN = re.compile(
    r"^\s*(?:(?:hello|hi|hey)(?:\s+(?:hello|hi|hey))*|"
    r"good\s+(?:morning|afternoon|evening)|"
    r"how\s+are\s+you\??|who\s+are\s+you\??|"
    r"ok(?:ay)?|bye|goodbye|"
    r"thanks(?:\s+a\s+lot)?|thank\s+you(?:\s+very\s+much)?)"
    r"[!.,\s]*$",
    re.IGNORECASE,
)


def _greeting_reply(message: str) -> str | None:
    if not _GREETING_PATTERN.match(message):
        return None
    lowered = message.casefold()
    if "thank" in lowered:
        return (
            "You're welcome! I'm VoltCare AI, your vehicle service assistant. "
            "Feel free to ask about vehicle services, maintenance, enquiries, "
            "appointments, or complaints anytime."
        )
    if "bye" in lowered:
        return (
            "Goodbye! Feel free to return anytime if you need help with "
            "vehicle services, enquiries, appointments, or complaints."
        )
    if re.search(r"\b(?:ok|okay)\b", lowered):
        return (
            "Got it! Let me know if you'd like to explore vehicle services, "
            "submit an enquiry, request an appointment, or raise a complaint."
        )
    return (
        "Hello! I'm VoltCare AI, your vehicle service assistant. "
        "I can help you explore vehicle services, ask maintenance questions, "
        "submit enquiries, request appointments, or raise complaints. "
        "How can I help you today?"
    )


_OUT_OF_SCOPE_PATTERN = re.compile(
    r"\b(?:capital of|cricket|weather|poem|joke|python program|"
    r"machine learning|prime minister|recommend a movie|stock market|"
    r"technology news|college assignment|mathematics problem)\b",
    re.IGNORECASE,
)


def _requested_intent(
    message: str,
    context: CustomerChatContext | None,
    draft: dict[str, str],
    service_code: str | None,
    previous_execution_status: str | None,
) -> Intent | None:
    if context is not None and context.requested_intent is not None:
        return context.requested_intent
    lowered = message.casefold()
    if re.search(
        r"\b(home service|doorstep|pickup|pick up|drop off|working hours|opening hours|"
        r"roadside assistance|emergency service|payment methods|discounts?)\b",
        lowered,
    ):
        return "faq"
    if re.search(
        r"\b(what is the use of this website|what is voltcare|what can i do here|"
        r"how does this website help|how can you help|can you help me|"
        r"purpose of this (?:application|website)|i need help with my (?:car|vehicle))\b",
        lowered,
    ):
        return "faq"
    if re.search(
        r"^(?:where|when|how|what)\b.*\b(service cent(?:re|er)|working hours|"
        r"opening hours|contact|handle|policy|confirmations?)\b",
        lowered,
    ):
        return "faq"
    if re.search(r"\b(explain|what|which|list|tell me about|included in)\b.*\b(services?|servicing|inspection|check)\b", lowered):
        return "service"
    if re.search(r"^(?:how much|what is the (?:price|cost))\b", lowered):
        return "service"
    if re.search(r"\b(book|booking|appointment|schedule|reschedule|cancel)\b", lowered):
        return "booking"
    if re.search(
        r"\b(enquiry|enquire|contact me|follow up|not charging|charging (?:slow|slowly|fast|fastly)|"
        r"batt(?:a|e)ry (?:issue|problem|drain)|won'?t start|overheating|strange noise|"
        r"making a .* noise|needs? (?:an? )?inspection|help repairing|"
        r"repairing my (?:car|vehicle)|inspect my (?:car|vehicle))\b",
        lowered,
    ):
        return "enquiry"
    workflow = draft.get("workflow")
    if (
        previous_execution_status == "needs_input"
        and workflow in _WORKFLOW_INTENTS
    ):
        return _WORKFLOW_INTENTS[workflow]
    if re.search(
        r"\b(complaint|complain|unhappy|dissatisfied|disappointed|"
        r"report a(?:n)? (?:problem|issue)|not repaired|poor service|unresolved issue|escalate)\b",
        lowered,
    ):
        return "complaint"
    if re.search(r"\b(book|booking|appointment|schedule|reschedule|cancel)\b", lowered):
        return "booking"
    if re.search(r"\b(book|booking|appointment|schedule|reschedule|cancel)\b", lowered):
        return "booking"
    if re.search(
        r"\b(enquiry|enquire|contact me|follow up|not charging|charging (?:slow|slowly|fast|fastly)|"
        r"batt(?:a|e)ry (?:issue|problem|drain)|won'?t start|overheating|strange noise|"
        r"making a .* noise|needs? (?:an? )?inspection|help repairing|"
        r"repairing my (?:car|vehicle)|inspect my (?:car|vehicle))\b",
        lowered,
    ):
        return "enquiry"
    if draft.get("workflow") == "booking" or (
        draft.get("service_code")
        and re.search(r"\b(next week|tomorrow|availability|available slot)\b", lowered)
    ):
        return "booking"
    if service_code is not None or re.search(
        r"\b(price|cost|service|services|maintenance|tyre|brake|battery)\b",
        lowered,
    ) or (
        draft.get("vehicle_category") is not None
        and re.search(r"\b(repair|support|offer)\b", lowered)
    ):
        return "service"
    if re.search(r"\b(what|how|why|when|where|who|tell me)\b", lowered):
        return "faq"
    if previous_execution_status != "completed":
        if draft.get("workflow") == "enquiry":
            return "enquiry"
        if draft.get("workflow") == "complaint":
            return "complaint"
    return None


def _missing_booking_fields(
    draft: dict[str, str],
    sensitive: dict[str, str],
) -> list[str]:
    missing: list[str] = []
    for key in ("make", "model", "vehicle_category"):
        if not draft.get(key):
            missing.append(key)
    if draft.get("vehicle_category") == "conventional" and not draft.get("fuel_type"):
        missing.append("fuel_type")
    for key in ("service_code", "issue_description", "requested_start_at"):
        if not draft.get(key):
            missing.append(key)
    if not sensitive.get("customer_name") or not sensitive.get("contact_number"):
        missing.append("customer_contact")
    return missing


def _booking_prompt(missing: list[str]) -> str:
    prompts = {
        "make": "vehicle make",
        "model": "vehicle model",
        "vehicle_category": "whether the vehicle is electric or conventional",
        "fuel_type": "petrol or diesel fuel type",
        "service_code": "an active configured service",
        "issue_description": "a short description of the service need or issue",
        "requested_start_at": "an exact future date and time",
        "customer_contact": "your name and 10-digit contact number",
    }
    details = ", ".join(prompts[field] for field in missing)
    message = "To request a booking, please provide " + details + "."
    if "requested_start_at" in missing:
        message += " A phrase such as “next week” is not precise enough to check availability."
    return message


def prepare_customer_turn(
    *,
    conversation_id: UUID,
    message: str,
    context: CustomerChatContext | None,
    previous_draft: dict[str, str],
    tools: Any,
    previous_execution_status: str | None = None,
    previous_intent: str | None = None,
    previous_reference: str | None = None,
) -> PreparedCustomerTurn:
    draft, sensitive = _merge_draft(message, context, previous_draft, tools)
    if context is None or context.requested_intent is None:
        greeting_reply = _greeting_reply(message)
        if greeting_reply is not None:
            return PreparedCustomerTurn(
                {
                    "conversation_id": str(conversation_id),
                    "message": message,
                },
                draft,
                greeting_reply,
            )
        if _OUT_OF_SCOPE_PATTERN.search(message):
            return PreparedCustomerTurn(
                {
                    "conversation_id": str(conversation_id),
                    "message": message,
                },
                draft,
                "I can only help with VoltCare AI vehicle services, enquiries, "
                "appointment requests, and complaints. How can I assist with your vehicle?",
            )
    service_code = draft.get("service_code")
    intent = _requested_intent(
        message,
        context,
        draft,
        service_code,
        previous_execution_status,
    )
    request: dict[str, Any] = {
        "conversation_id": str(conversation_id),
        "message": message,
    }

    if intent is None:
        if draft.get("make") or draft.get("model"):
            reply = (
                "What would you like help with? I can check configured services "
                "and prices or help you request a booking."
            )
        else:
            reply = None
        return PreparedCustomerTurn(request, draft, reply)

    request["requested_intent"] = intent
    if intent == "booking":
        draft["workflow"] = "booking"
        missing = _missing_booking_fields(draft, sensitive)
        if missing:
            return PreparedCustomerTurn(request, draft, _booking_prompt(missing))
        try:
            booking = BookingRequestCreate.model_validate(
                {
                    **{
                        key: draft[key]
                        for key in (
                            "vehicle_category",
                            "fuel_type",
                            "make",
                            "model",
                            "service_code",
                            "issue_description",
                            "requested_start_at",
                            "requested_end_at",
                        )
                        if key in draft
                    },
                    **sensitive,
                }
            )
        except ValidationError:
            return PreparedCustomerTurn(
                request,
                draft,
                "Please provide valid booking details, including a future appointment "
                "date and time.",
            )
        request["booking_request"] = booking.model_dump(mode="python")
    elif intent == "service":
        service_query: dict[str, str] = {}
        if service_code is not None:
            service_query["service_code"] = service_code
        if draft.get("vehicle_category"):
            service_query["vehicle_category"] = draft["vehicle_category"]
        if service_query:
            request["service_query"] = service_query
    elif intent == "enquiry":
        draft["workflow"] = "enquiry"
        new_issue = _enquiry_description(message)
        if new_issue:
            existing_issue = draft.get("issue_description")
            if not existing_issue:
                draft["issue_description"] = new_issue[:2000]
            elif new_issue.casefold() not in existing_issue.casefold():
                separator = " " if existing_issue.endswith((".", "!", "?")) else ". "
                draft["issue_description"] = f"{existing_issue}{separator}{new_issue}"[:2000]
        required = (
            "customer_name",
            "contact_number",
            "vehicle_category",
            "make",
            "model",
            "service_code",
            "issue_description",
        )
        missing = [field for field in required if not (sensitive.get(field) or draft.get(field))]
        if draft.get("vehicle_category") == "conventional" and not draft.get("fuel_type"):
            missing.append("fuel_type")
        if missing:
            labels = {
                "customer_name": "your name",
                "contact_number": "your 10-digit contact number",
                "vehicle_category": "vehicle category",
                "make": "vehicle make",
                "model": "vehicle model",
                "service_code": "an active configured service",
                "issue_description": "a short description of your enquiry",
                "fuel_type": "petrol or diesel fuel type",
            }
            return PreparedCustomerTurn(
                request,
                draft,
                "To submit an enquiry, please provide " + ", ".join(labels[item] for item in missing) + ".",
            )
        try:
            enquiry = EnquiryCreate.model_validate(
                {
                    **{
                        key: draft[key]
                        for key in (
                            "vehicle_category",
                            "fuel_type",
                            "make",
                            "model",
                            "service_code",
                            "issue_description",
                        )
                        if key in draft
                    },
                    **sensitive,
                }
            )
        except ValidationError:
            return PreparedCustomerTurn(
                request,
                draft,
                "Please provide complete and valid enquiry details, including the "
                "correct vehicle fuel type where applicable.",
            )
        request["enquiry"] = enquiry.model_dump(mode="python")
    elif intent == "complaint":
        if (
            previous_execution_status == "completed"
            and previous_intent == "complaint"
            and previous_reference
        ):
            preserved_draft = {
                key: value for key, value in previous_draft.items() if key in _DRAFT_FIELDS
            }
            return PreparedCustomerTurn(request, preserved_draft)

        draft["workflow"] = "complaint"
        labels = _labeled_values(message)
        if labels.get("description") is None and (
            context is None or context.description is None
        ):
            new_description = _complaint_description(message)
            if new_description is not None:
                draft["description"] = _append_complaint_description(
                    draft.get("description"),
                    new_description,
                )
        if draft.get("category") is None:
            inferred_category = _infer_complaint_category(message, labels)
            if inferred_category is not None:
                draft["category"] = inferred_category
        required = (
            "customer_name",
            "contact_number",
            "vehicle_category",
            "make",
            "model",
            "category",
            "description",
        )
        missing = [field for field in required if not (sensitive.get(field) or draft.get(field))]
        if draft.get("vehicle_category") == "conventional" and not draft.get("fuel_type"):
            missing.append("fuel_type")
        if missing:
            labels = {
                "customer_name": "your name",
                "contact_number": "your 10-digit contact number",
                "vehicle_category": "vehicle category",
                "make": "vehicle make",
                "model": "vehicle model",
                "category": "complaint category",
                "description": "a description of the complaint",
                "fuel_type": "petrol or diesel fuel type",
            }
            return PreparedCustomerTurn(
                request,
                draft,
                "To record a complaint, please provide " + ", ".join(labels[item] for item in missing) + ".",
            )
        try:
            complaint = ComplaintCreate.model_validate(
                {
                    **{
                        key: draft[key]
                        for key in (
                            "vehicle_category",
                            "fuel_type",
                            "make",
                            "model",
                            "category",
                            "description",
                        )
                        if key in draft
                    },
                    **sensitive,
                }
            )
        except ValidationError:
            return PreparedCustomerTurn(
                request,
                draft,
                "Please provide complete and valid complaint details.",
            )
        request["complaint"] = complaint.model_dump(mode="python")

    return PreparedCustomerTurn(request, draft)
