from __future__ import annotations

import os
import operator
import re
import hmac
import logging
from collections.abc import Mapping
from time import perf_counter
from typing import Annotated, Any, Literal, TypedDict
from uuid import UUID, uuid4

from groq import APIError
from langchain_groq import ChatGroq
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from persistence.postgres_storage import PostgresStorage
from specialists.booking_agent import handle_booking
from specialists.complaint_agent import handle_complaint
from specialists.contracts import (
    ActivityAgentName,
    AgentActivityRecord,
    CustomerConversationContext,
    Intent,
    SpecialistExecutionResult,
)
from specialists.enquiry_agent import handle_enquiry
from specialists.faq_agent import handle_faq
from specialists.models import IntentDecision
from specialists.postgres_tools import PostgresAgentTools
from specialists.service_agent import handle_service

_PAYLOAD_INTENTS: tuple[tuple[str, Intent], ...] = (
    ("faq_query", "faq"),
    ("service_query", "service"),
    ("enquiry", "enquiry"),
    ("booking_request", "booking"),
    ("complaint", "complaint"),
)
_REQUEST_FIELDS = {
    "conversation_id",
    "message",
    "requested_intent",
    "faq_query",
    "service_query",
    "enquiry",
    "booking_request",
    "complaint",
    "customer_name",
    "contact_number",
    "contact_email",
    "vehicle_category",
    "fuel_type",
    "make",
    "model",
    "service_code",
    "issue_description",
    "preferred_date",
    "requested_start_at",
    "requested_end_at",
    "category",
    "description",
    "query",
}
logger = logging.getLogger(__name__)


class ApplicationGraphState(TypedDict, total=False):
    conversation_id: str
    conversation_capability_hash: str
    customer_turn_fingerprint: str
    chat_draft: dict[str, str]
    turn_count: Annotated[int, operator.add]
    turn_summaries: Annotated[list[dict[str, str]], operator.add]
    intent: Intent | None
    agent_name: str
    execution_status: Literal["completed", "needs_input", "failed"]
    agent_response: str
    reference: str | None
    booking_proposal_id: str | None
    booking_proposal_status: Literal[
        "AWAITING_AVAILABILITY", "PENDING_OWNER_APPROVAL"
    ] | None
    proposed_slot_starts_at: str | None
    booking_decision: Literal["APPROVED", "REJECTED"] | None
    booking_id: str | None


class ApplicationGraphContext(TypedDict, total=False):
    request: dict[str, Any]
    intake_response: str
    status_response: str
    customer_turn_fingerprint: str


class ApplicationGraphOutput(TypedDict, total=False):
    conversation_id: str
    turn_count: int
    intent: Intent | None
    agent_name: str
    execution_status: Literal["completed", "needs_input", "failed"]
    agent_response: str
    reference: str | None


def _safe_validation_response(error: ValidationError) -> str:
    fields = {
        str(part)
        for item in error.errors(include_input=False)
        for part in item.get("loc", ())
        if str(part) in _REQUEST_FIELDS
    }
    if fields:
        return "Please provide valid request details for: " + ", ".join(sorted(fields)) + "."
    return "Please provide one valid request with all required details."


def _payload_intent(context: CustomerConversationContext) -> Intent | None:
    for field, intent in _PAYLOAD_INTENTS:
        if getattr(context, field) is not None:
            return intent
    return None


def _infer_intent(message: str) -> Intent | None:
    value = message.lower()
    if re.search(r"\b(complaint|complain|unresolved issue|escalate)\b", value):
        return "complaint"
    if re.search(r"\b(book|booking|appointment|available slot)\b", value):
        return "booking"
    if re.search(r"\b(enquiry|enquire|contact me|my name is|contact number)\b", value):
        return "enquiry"
    if re.search(
        r"\b(price|cost|service|maintenance|tyre|brake|battery check)\b",
        value,
    ):
        return "service"
    if re.search(r"\b(what|how|why|when|where|who|tell me)\b", value):
        return "faq"
    return None


def _redact_contact_details(message: str) -> str:
    value = re.sub(
        r"(?<!\d)(?:\+?\d{1,3}[-.\s]?)?(?:\d[-.\s]?){10}(?!\d)",
        "[REDACTED PHONE]",
        message,
    )
    return re.sub(
        r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        "[REDACTED EMAIL]",
        value,
    )


def _classify_ambiguous_request(message: str) -> IntentDecision | None:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return None

    classifier = ChatGroq(
        model="openai/gpt-oss-20b",
        temperature=0,
        max_retries=2,
    ).with_structured_output(IntentDecision, method="json_mode")
    prompt = (
        "Return a JSON object with one field named intent. Classify the customer "
        "request as one of: faq (general EV care or policy questions), "
        "service (available services, diagnostics, packages, or estimates), "
        "enquiry (requesting a callback, follow-up, or submitting an enquiry), "
        "booking (reserving or scheduling an appointment slot), or "
        "complaint (dissatisfaction, unresolved issue, or post-service problem). "
        f"Do not answer it. Request: {_redact_contact_details(message)}"
    )
    result = classifier.invoke(prompt)
    return IntentDecision.model_validate(result)


def _as_result(
    agent_name: Intent,
    response: dict[str, Any],
) -> dict[str, Any]:
    result = SpecialistExecutionResult(
        agent_name=agent_name,
        execution_status=response["execution_status"],
        agent_response=response["agent_response"],
        reference=response.get("reference")
        or response.get("enquiry_id")
        or response.get("booking_id")
        or response.get("complaint_id"),
    )
    return result.model_dump()


def _turn_summary(role: Literal["user", "assistant"], content: str) -> dict[str, str]:
    return {"role": role, "content": content}


def _record_agent_activity(
    tools: PostgresAgentTools,
    conversation_id: UUID,
    agent_name: ActivityAgentName,
    intent: Intent | None,
    execution_status: Literal["COMPLETED", "NEEDS_INPUT", "FAILED"],
    started_at: float,
) -> None:
    record = AgentActivityRecord(
        conversation_id=conversation_id,
        agent_name=agent_name,
        intent=intent,
        execution_status=execution_status,
        duration_ms=max(0, int((perf_counter() - started_at) * 1000)),
    )
    try:
        tools.record_activity(record)
    except SQLAlchemyError as error:
        logger.warning("Agent activity persistence failed: %s", type(error).__name__)


def _specialist_node(
    agent_name: Intent,
    handler: Any,
    tools: PostgresAgentTools,
):
    def run(
        state: ApplicationGraphState,
        runtime: Runtime[ApplicationGraphContext],
    ) -> dict[str, Any]:
        started_at = perf_counter()
        try:
            context = CustomerConversationContext.model_validate(
                runtime.context["request"]
            )
        except ValidationError as error:
            response = {
                "agent_response": _safe_validation_response(error),
                "execution_status": "needs_input",
            }
            _record_agent_activity(
                tools,
                UUID(state["conversation_id"]),
                agent_name,
                agent_name,
                "NEEDS_INPUT",
                started_at,
            )
            return {
                **_as_result(agent_name, response),
                "turn_summaries": [
                    _turn_summary("assistant", response["agent_response"])
                ],
                **(
                    {"customer_turn_fingerprint": runtime.context["customer_turn_fingerprint"]}
                    if runtime.context.get("customer_turn_fingerprint")
                    and response["execution_status"] != "failed"
                    else {}
                ),
            }

        try:
            if agent_name == "faq":
                message = (
                    context.faq_query.query
                    if context.faq_query is not None
                    else context.message
                )
                response = handler(message, postgres_tools=tools)
            elif agent_name == "service":
                response = handler(
                    context.message,
                    context.service_query.model_dump(mode="python")
                    if context.service_query is not None
                    else None,
                    postgres_tools=tools,
                )
            elif agent_name == "enquiry":
                response = handler(
                    context.enquiry.model_dump(mode="python")
                    if context.enquiry is not None
                    else None,
                    postgres_tools=tools,
                )
            elif agent_name == "booking":
                response = handler(
                    context.booking_request.model_dump(mode="python")
                    if context.booking_request is not None
                    else None,
                    postgres_tools=tools,
                    graph_thread_id=CustomerGraphRuntime.thread_id_for(
                        context.conversation_id
                    ),
                )
            else:
                response = handler(
                    context.complaint.model_dump(mode="python")
                    if context.complaint is not None
                    else None,
                    postgres_tools=tools,
                )
        except SQLAlchemyError:
            response = {
                "agent_response": (
                    "I couldn't access the configured business records. "
                    "Please try again later."
                ),
                "execution_status": "failed",
            }

        result = {
            **_as_result(agent_name, response),
            "turn_summaries": [
                _turn_summary("assistant", response["agent_response"])
            ],
        }
        activity_status = {
            "completed": "COMPLETED",
            "needs_input": "NEEDS_INPUT",
            "failed": "FAILED",
        }[result["execution_status"]]
        _record_agent_activity(
            tools,
            context.conversation_id,
            agent_name,
            agent_name,
            activity_status,
            started_at,
        )
        if (
            runtime.context.get("customer_turn_fingerprint")
            and response["execution_status"] != "failed"
        ):
            result["customer_turn_fingerprint"] = runtime.context[
                "customer_turn_fingerprint"
            ]
        if agent_name == "booking":
            result.update(
                booking_proposal_id=response.get("proposal_id"),
                booking_proposal_status=response.get("proposal_status"),
                proposed_slot_starts_at=response.get("proposed_slot_starts_at"),
            )
        return result

    return run


class CustomerGraphRuntime:
    def __init__(self, graph: Any, recursion_limit: int = 8):
        self._graph = graph
        self._recursion_limit = recursion_limit

    @staticmethod
    def thread_id_for(conversation_id: str | UUID) -> str:
        try:
            parsed_id = (
                conversation_id
                if isinstance(conversation_id, UUID)
                else UUID(conversation_id)
            )
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("conversation_id must be a UUIDv4.") from error
        if parsed_id.version != 4:
            raise ValueError("conversation_id must be a UUIDv4.")
        return f"voltcare:customer:{parsed_id.hex}"

    @staticmethod
    def validate_thread_id(thread_id: str) -> UUID:
        prefix = "voltcare:customer:"
        if not isinstance(thread_id, str) or not thread_id.startswith(prefix):
            raise ValueError("A valid customer graph thread ID is required.")
        raw_id = thread_id[len(prefix):]
        try:
            conversation_id = UUID(hex=raw_id)
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("A valid customer graph thread ID is required.") from error
        if (
            conversation_id.version != 4
            or CustomerGraphRuntime.thread_id_for(conversation_id) != thread_id
        ):
            raise ValueError("A valid customer graph thread ID is required.")
        return conversation_id

    def invoke(
        self,
        request: Mapping[str, Any],
        *,
        conversation_capability_hash: str | None = None,
        chat_draft: dict[str, str] | None = None,
        intake_response: str | None = None,
        status_response: str | None = None,
        customer_turn_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(request, Mapping):
            raise TypeError("Customer graph input must be a mapping.")

        request_context = dict(request)
        raw_id = request_context.get("conversation_id")
        if raw_id is None:
            conversation_id = uuid4()
        else:
            try:
                conversation_id = (
                    raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))
                )
            except (ValueError, TypeError, AttributeError) as error:
                raise ValueError("conversation_id must be a UUIDv4.") from error
            if conversation_id.version != 4:
                raise ValueError("conversation_id must be a UUIDv4.")

        conversation_id_value = str(conversation_id)
        request_context["conversation_id"] = conversation_id_value
        initial_state: dict[str, Any] = {
            "conversation_id": conversation_id_value,
        }
        if conversation_capability_hash is not None:
            initial_state["conversation_capability_hash"] = conversation_capability_hash
        if chat_draft is not None:
            initial_state["chat_draft"] = dict(chat_draft)
        runtime_context: ApplicationGraphContext = {"request": request_context}
        if intake_response is not None:
            runtime_context["intake_response"] = intake_response
        if status_response is not None:
            runtime_context["status_response"] = status_response
        if customer_turn_fingerprint is not None:
            runtime_context["customer_turn_fingerprint"] = customer_turn_fingerprint
        return self._graph.invoke(
            initial_state,
            {
                "configurable": {
                    "thread_id": self.thread_id_for(conversation_id),
                },
                "recursion_limit": self._recursion_limit,
            },
            context=runtime_context,
        )

    def get_public_conversation(
        self,
        conversation_id: str | UUID,
        supplied_capability_hash: str,
        supplied_turn_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        thread_id = self.thread_id_for(conversation_id)
        config = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": self._recursion_limit,
        }
        snapshot = self._graph.get_state(config)
        state = snapshot.values or {}
        saved_hash = state.get("conversation_capability_hash")
        if (
            not isinstance(saved_hash, str)
            or not isinstance(supplied_capability_hash, str)
            or not hmac.compare_digest(saved_hash, supplied_capability_hash)
        ):
            raise ValueError("The conversation is unavailable.")

        pending_approval = any(
            pending
            for task in snapshot.tasks
            for pending in task.interrupts
        )
        draft = state.get("chat_draft", {})
        safe_draft = (
            {key: value for key, value in draft.items() if isinstance(value, str)}
            if isinstance(draft, dict)
            else {}
        )
        return {
            "chat_draft": safe_draft,
            "agent_name": state.get("agent_name"),
            "execution_status": state.get("execution_status"),
            "agent_response": state.get("agent_response"),
            "intent": state.get("intent"),
            "reference": state.get("reference"),
            "booking_decision": state.get("booking_decision"),
            "booking_pending": pending_approval,
            "booking_proposal_exists": bool(state.get("booking_proposal_id")),
            "duplicate_customer_turn": bool(
                supplied_turn_fingerprint
                and isinstance(state.get("customer_turn_fingerprint"), str)
                and hmac.compare_digest(
                    state["customer_turn_fingerprint"],
                    supplied_turn_fingerprint,
                )
            ),
        }

    def resume_booking_decision(
        self,
        thread_id: str,
        *,
        proposal_id: str,
        decision: Literal["APPROVED", "REJECTED"],
        booking_id: str | None,
        storage: PostgresStorage,
    ) -> dict[str, Any]:
        self.validate_thread_id(thread_id)
        try:
            parsed_proposal_id = UUID(proposal_id)
            parsed_booking_id = UUID(booking_id) if booking_id is not None else None
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("The booking decision reference is invalid.") from error
        if decision == "APPROVED" and parsed_booking_id is None:
            raise ValueError("An approved decision requires a booking reference.")
        if decision == "REJECTED" and parsed_booking_id is not None:
            raise ValueError("A rejected decision cannot include a booking reference.")

        config = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": self._recursion_limit,
        }
        snapshot = self._graph.get_state(config)
        state = snapshot.values or {}
        if state.get("booking_proposal_id") != str(parsed_proposal_id):
            raise ValueError("The proposal does not match the paused conversation.")

        interrupts = [
            pending
            for task in snapshot.tasks
            for pending in task.interrupts
        ]
        if interrupts:
            if len(interrupts) != 1:
                raise ValueError("The conversation has an unexpected interruption.")
            interrupt_value = interrupts[0].value
            if (
                not isinstance(interrupt_value, dict)
                or interrupt_value.get("proposal_id") != str(parsed_proposal_id)
            ):
                raise ValueError("The interruption does not match the proposal.")
            self._graph.invoke(
                Command(
                    resume={
                        "proposal_id": str(parsed_proposal_id),
                        "decision": decision,
                        "booking_id": str(parsed_booking_id)
                        if parsed_booking_id is not None
                        else None,
                    }
                ),
                config,
            )
        elif (
            state.get("booking_decision") != decision
            or state.get("booking_id")
            != (str(parsed_booking_id) if parsed_booking_id is not None else None)
        ):
            raise ValueError("The conversation is not paused for this decision.")

        completed = self._graph.get_state(config).values or {}
        if (
            completed.get("booking_decision") != decision
            or completed.get("booking_proposal_id") != str(parsed_proposal_id)
            or completed.get("booking_id")
            != (str(parsed_booking_id) if parsed_booking_id is not None else None)
        ):
            raise RuntimeError("The booking conversation did not resume successfully.")

        proposal = storage.get_booking_proposal_workflow(parsed_proposal_id)
        if (
            proposal["status"] != decision
            or proposal["graph_thread_id"] != thread_id
            or (
                str(proposal["booking_id"]) if proposal["booking_id"] is not None else None
            )
            != (str(parsed_booking_id) if parsed_booking_id is not None else None)
        ):
            raise ValueError("The persisted booking decision does not match the conversation.")
        return completed


def create_application_graph(
    storage: PostgresStorage,
    *,
    checkpointer: PostgresSaver,
    tools: PostgresAgentTools | None = None,
):
    if not isinstance(storage, PostgresStorage):
        raise TypeError("The application graph requires PostgresStorage.")
    if tools is None:
        tools = PostgresAgentTools(storage)
    elif not isinstance(tools, PostgresAgentTools):
        raise TypeError("The application graph requires PostgresAgentTools.")
    elif tools.storage is not storage:
        raise ValueError("PostgresAgentTools must use the graph's PostgresStorage.")
    if not isinstance(checkpointer, PostgresSaver):
        raise TypeError("The application graph requires a PostgreSQL checkpointer.")

    def supervisor(
        state: ApplicationGraphState,
        runtime: Runtime[ApplicationGraphContext],
    ) -> dict[str, Any]:
        started_at = perf_counter()

        def finish(
            result: dict[str, Any],
            execution_status: Literal["COMPLETED", "NEEDS_INPUT", "FAILED"],
            intent: Intent | None = None,
        ) -> dict[str, Any]:
            _record_agent_activity(
                tools,
                UUID(state["conversation_id"]),
                "supervisor",
                intent,
                execution_status,
                started_at,
            )
            return result

        try:
            context = CustomerConversationContext.model_validate(
                runtime.context["request"]
            )
        except ValidationError as error:
            response = _safe_validation_response(error)
            return finish({
                "conversation_id": state["conversation_id"],
                "turn_count": 1,
                "turn_summaries": [
                    _turn_summary("user", "[invalid request]"),
                    _turn_summary("assistant", response),
                ],
                "intent": None,
                "agent_name": "supervisor",
                "execution_status": "needs_input",
                "agent_response": response,
                "reference": None,
            }, "NEEDS_INPUT")

        intake_response = runtime.context.get("intake_response")
        status_response = runtime.context.get("status_response")
        if status_response is not None:
            intent = context.requested_intent or state.get("intent")
            return finish({
                "conversation_id": state["conversation_id"],
                "turn_count": 1,
                "turn_summaries": [
                    _turn_summary("user", "[status request]"),
                    _turn_summary("assistant", status_response),
                ],
                "intent": intent,
                "agent_name": "supervisor",
                "execution_status": "completed",
                "agent_response": status_response,
                "reference": state.get("reference"),
                **(
                    {"customer_turn_fingerprint": runtime.context["customer_turn_fingerprint"]}
                    if runtime.context.get("customer_turn_fingerprint")
                    else {}
                ),
            }, "COMPLETED", intent)
        if intake_response is not None:
            return finish({
                "conversation_id": state["conversation_id"],
                "turn_count": 1,
                "turn_summaries": [
                    _turn_summary("user", "[customer turn]"),
                    _turn_summary("assistant", intake_response),
                ],
                "intent": None,
                "agent_name": "supervisor",
                "execution_status": "needs_input",
                "agent_response": intake_response,
                "reference": None,
                **(
                    {"customer_turn_fingerprint": runtime.context["customer_turn_fingerprint"]}
                    if runtime.context.get("customer_turn_fingerprint")
                    else {}
                ),
            }, "NEEDS_INPUT", context.requested_intent or _payload_intent(context))

        intent = (
            context.requested_intent
            or _payload_intent(context)
            or _infer_intent(context.message)
        )
        if intent is None and not context.message:
            response = "Please describe what you need help with."
            return finish({
                "conversation_id": state["conversation_id"],
                "turn_count": 1,
                "turn_summaries": [
                    _turn_summary("user", "[unclassified request]"),
                    _turn_summary("assistant", response),
                ],
                "intent": None,
                "agent_name": "supervisor",
                "execution_status": "needs_input",
                "agent_response": response,
                "reference": None,
            }, "NEEDS_INPUT")

        if intent is None:
            try:
                decision = _classify_ambiguous_request(context.message)
            except ValidationError:
                logger.warning("Supervisor returned invalid structured output")
                decision = None
            except APIError as error:
                logger.warning(
                    "Supervisor classification failed: %s", type(error).__name__
                )
                response = (
                    "The request-routing service is temporarily unavailable. "
                    "Please try again later."
                )
                return finish({
                    "conversation_id": state["conversation_id"],
                    "turn_count": 1,
                    "turn_summaries": [
                        _turn_summary("user", "[unclassified request]"),
                        _turn_summary("assistant", response),
                    ],
                    "intent": None,
                    "agent_name": "supervisor",
                    "execution_status": "failed",
                    "agent_response": response,
                    "reference": None,
                }, "FAILED")
            if decision is None:
                response = (
                    "I couldn't determine which team can help. Please rephrase "
                    "your request or choose FAQ, service, enquiry, booking, or complaint."
                )
                return finish({
                    "conversation_id": state["conversation_id"],
                    "turn_count": 1,
                    "turn_summaries": [
                        _turn_summary("user", "[unclassified request]"),
                        _turn_summary("assistant", response),
                    ],
                    "intent": None,
                    "agent_name": "supervisor",
                    "execution_status": "needs_input",
                    "agent_response": response,
                    "reference": None,
                }, "NEEDS_INPUT")
            intent = decision.intent

        validated_decision = IntentDecision.model_validate({"intent": intent})
        if (
            validated_decision.intent == "complaint"
            and state.get("intent") == "complaint"
            and state.get("execution_status") == "completed"
            and isinstance(state.get("reference"), str)
            and state.get("reference")
        ):
            existing_reference = state["reference"]
            response = (
                f"Your complaint was already recorded. Reference: {existing_reference}. "
                "Start a new conversation to submit another complaint."
            )
            return finish({
                "conversation_id": state["conversation_id"],
                "turn_count": 1,
                "turn_summaries": [
                    _turn_summary("user", "[complaint duplicate]"),
                    _turn_summary("assistant", response),
                ],
                "intent": "complaint",
                "agent_name": "supervisor",
                "execution_status": "completed",
                "agent_response": response,
                "reference": existing_reference,
                **(
                    {"customer_turn_fingerprint": runtime.context["customer_turn_fingerprint"]}
                    if runtime.context.get("customer_turn_fingerprint")
                    else {}
                ),
            }, "COMPLETED", "complaint")

        user_summary = f"[{validated_decision.intent} request]"
        return finish({
            "conversation_id": state["conversation_id"],
            "turn_count": 1,
            "turn_summaries": [_turn_summary("user", user_summary)],
            "intent": validated_decision.intent,
            "agent_name": "",
            "execution_status": "needs_input",
            "agent_response": "",
            "reference": None,
        }, "COMPLETED", validated_decision.intent)

    workflow = StateGraph(
        ApplicationGraphState,
        context_schema=ApplicationGraphContext,
        output_schema=ApplicationGraphOutput,
    )
    workflow.add_node("supervisor", supervisor)
    for name, handler in (
        ("faq", handle_faq),
        ("service", handle_service),
        ("enquiry", handle_enquiry),
        ("booking", handle_booking),
        ("complaint", handle_complaint),
    ):
        workflow.add_node(name, _specialist_node(name, handler, tools))

    def booking_approval(
        state: ApplicationGraphState,
        runtime: Runtime[ApplicationGraphContext],
    ) -> dict[str, Any]:
        del runtime
        proposal_id = state.get("booking_proposal_id")
        if not proposal_id or state.get("booking_proposal_status") != "PENDING_OWNER_APPROVAL":
            raise RuntimeError("The booking proposal cannot enter owner approval.")
        decision_payload = interrupt(
            {
                "proposal_id": proposal_id,
                "reference": state.get("reference"),
                "proposed_slot_starts_at": state.get("proposed_slot_starts_at"),
            }
        )
        if (
            not isinstance(decision_payload, dict)
            or decision_payload.get("proposal_id") != proposal_id
            or decision_payload.get("decision") not in {"APPROVED", "REJECTED"}
        ):
            raise ValueError("The booking decision does not match the paused proposal.")
        decision = decision_payload["decision"]
        booking_id = decision_payload.get("booking_id")
        proposal = tools.storage.get_booking_proposal_workflow(UUID(proposal_id))
        if (
            proposal["status"] != decision
            or proposal["graph_thread_id"]
            != CustomerGraphRuntime.thread_id_for(state["conversation_id"])
            or (
                str(proposal["booking_id"]) if proposal["booking_id"] is not None else None
            )
            != booking_id
        ):
            raise ValueError("The booking decision is not committed for this proposal.")

        if decision == "APPROVED":
            message = (
                "The owner approved your booking proposal and the booking is confirmed."
            )
            execution_status = "completed"
        else:
            message = (
                "The owner rejected your booking proposal. No booking was created."
            )
            execution_status = "completed"
        return {
            "booking_decision": decision,
            "booking_id": booking_id,
            "execution_status": execution_status,
            "agent_response": message,
            "turn_summaries": [_turn_summary("assistant", message)],
        }

    workflow.add_edge(START, "supervisor")
    workflow.add_conditional_edges(
        "supervisor",
        lambda state: (
            END
            if state.get("agent_name") == "supervisor"
            else state.get("intent") or END
        ),
        {
            "faq": "faq",
            "service": "service",
            "enquiry": "enquiry",
            "booking": "booking",
            "complaint": "complaint",
            END: END,
        },
    )
    workflow.add_node("booking_approval", booking_approval)
    for name in ("faq", "service", "enquiry", "complaint"):
        workflow.add_edge(name, END)
    workflow.add_conditional_edges(
        "booking",
        lambda state: (
            "booking_approval"
            if state.get("booking_proposal_status") == "PENDING_OWNER_APPROVAL"
            else END
        ),
        {"booking_approval": "booking_approval", END: END},
    )
    workflow.add_edge("booking_approval", END)
    return CustomerGraphRuntime(
        workflow.compile(checkpointer=checkpointer),
    )
