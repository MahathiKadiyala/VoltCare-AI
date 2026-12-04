import os
import re
from typing import Literal, TypedDict
from uuid import uuid4

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph

from specialists.booking_agent import handle_booking
from specialists.complaint_agent import handle_complaint
from specialists.enquiry_agent import handle_enquiry
from specialists.faq_agent import handle_faq
from specialists.models import IntentDecision
from specialists.service_agent import handle_service
from storage import SQLiteStorage, Storage

Intent = Literal["faq", "service", "enquiry", "booking", "complaint"]


class CustomerState(TypedDict, total=False):
    message: str
    conversation_id: str
    requested_intent: Intent
    intent: Intent
    vehicle_details: dict
    customer_details: dict
    service_request: dict
    booking_information: dict
    complaint_information: dict
    request_data: dict
    agent_response: str
    execution_status: str
    agent: str
    enquiry_id: str
    booking_id: str
    complaint_id: str
    service: dict
    services: list[dict]


def _infer_intent(message: str) -> Intent:
    value = message.lower()
    if re.search(r"\b(complaint|complain|unresolved issue|escalate)\b", value):
        return "complaint"
    if re.search(r"\b(book|booking|appointment|available slot)\b", value):
        return "booking"
    if re.search(r"\b(enquiry|enquire|contact me|my name is|contact number)\b", value):
        return "enquiry"
    if re.search(r"\b(price|cost|service|maintenance|tyre|brake|battery check)\b", value):
        return "service"
    return "faq"


def _classify(state: CustomerState) -> dict:
    request_data = state.get("request_data", {})
    requested = state.get("requested_intent")
    if requested:
        intent = requested
        result = {
            "intent": intent,
            "conversation_id": state.get("conversation_id") or str(uuid4()),
        }
        if request_data:
            result["customer_details"] = {
                key: request_data[key]
                for key in ("customer_name", "contact_number")
                if key in request_data
            }
            result["vehicle_details"] = {
                key: request_data[key]
                for key in (
                    "vehicle_category",
                    "fuel_type",
                    "make",
                    "model",
                )
                if key in request_data
            }
            if intent == "enquiry":
                result["service_request"] = request_data
            elif intent == "booking":
                result["booking_information"] = request_data
            elif intent == "complaint":
                result["complaint_information"] = request_data
        return result

    message = state.get("message", "").strip()
    if not message:
        return {
            "intent": "faq",
            "execution_status": "needs_input",
            "agent_response": "Please enter a question or select a service task.",
            "conversation_id": state.get("conversation_id") or str(uuid4()),
        }

    matched = _infer_intent(message)
    if matched != "faq" or any(
        phrase in message.lower()
        for phrase in ("what", "how", "why", "when", "where", "tell me")
    ):
        return {
            "intent": matched,
            "conversation_id": state.get("conversation_id") or str(uuid4()),
        }

    load_dotenv()
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GROQ_API_KEY is required to classify this ambiguous request."
        )

    classifier = ChatGroq(
        model="openai/gpt-oss-20b",
        temperature=0,
        max_retries=2,
    ).with_structured_output(IntentDecision, method="json_mode")
    classification_text = re.sub(
        r"(?<!\d)(?:\+?\d{1,3}[-.\s]?)?(?:\d[-.\s]?){10}(?!\d)",
        "[REDACTED PHONE]",
        message,
    )
    classification_text = re.sub(
        r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        "[REDACTED EMAIL]",
        classification_text,
    )
    decision = classifier.invoke(
        "Classify the customer request as faq, service, enquiry, booking, "
        "or complaint. Do not answer it. "
        f"Request: {classification_text}"
    )
    return {
        "intent": decision.intent,
        "conversation_id": state.get("conversation_id") or str(uuid4()),
    }


def create_customer_graph(storage: Storage | None = None):
    business_storage = storage or SQLiteStorage()
    workflow = StateGraph(CustomerState)
    workflow.add_node("supervisor", _classify)
    workflow.add_node(
        "faq",
        lambda state: handle_faq(state.get("message", "")),
    )
    workflow.add_node(
        "service",
        lambda state: handle_service(
            state.get("message", ""),
            state.get("request_data"),
        ),
    )
    workflow.add_node(
        "enquiry",
        lambda state: handle_enquiry(
            state.get("request_data", {}),
            business_storage,
        ),
    )
    workflow.add_node(
        "booking",
        lambda state: handle_booking(
            state.get("request_data", {}),
            business_storage,
        ),
    )
    workflow.add_node(
        "complaint",
        lambda state: handle_complaint(
            state.get("request_data", {}),
            business_storage,
        ),
    )
    workflow.add_edge(START, "supervisor")
    workflow.add_conditional_edges(
        "supervisor",
        lambda state: state["intent"],
        {
            "faq": "faq",
            "service": "service",
            "enquiry": "enquiry",
            "booking": "booking",
            "complaint": "complaint",
        },
    )
    for node in ("faq", "service", "enquiry", "booking", "complaint"):
        workflow.add_edge(node, END)
    return workflow.compile()
