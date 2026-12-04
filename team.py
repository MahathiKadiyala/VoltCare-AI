from typing import Literal, TypedDict

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from agents import (
    decline_agent,
    marketing_agent,
    owner_approval_agent,
    operations_agent,
    sales_support_agent,
)

load_dotenv()


class TeamState(TypedDict, total=False):
    message: str
    reply: str
    service_request: dict
    approved: bool
    invoice: str
    post: str
    done: bool
    next: str


class Decision(BaseModel):
    next: Literal["marketing", "sales", "operations", "FINISH"]
    reason: str


supervisor_llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0.0,
    max_retries=2,
)
decision_llm = supervisor_llm.with_structured_output(
    Decision,
    method="json_mode",
)


def supervisor(state: TeamState):
    message = state.get("message", "").strip()
    lowered = message.lower()

    if state.get("done"):
        decision = Decision(
            next="FINISH",
            reason="The assigned agent has completed the task.",
        )
    elif lowered.startswith("owner:"):
        decision = Decision(
            next="marketing",
            reason="The owner requested promotional content.",
        )
    elif state.get("service_request") and not state.get("done"):
        request = state["service_request"]
        required = [
            "customer_name",
            "contact_number",
            "vehicle_model",
            "service_type",
            "preferred_date",
            "issue_description",
        ]
        complete = all(str(request.get(key, "")).strip() for key in required)
        if complete:
            decision = Decision(
                next="operations",
                reason="The complete service request requires owner approval.",
            )
        else:
            decision = Decision(
                next="FINISH",
                reason="The sales agent requested missing customer information.",
            )
    elif state.get("approved") is True:
        decision = Decision(
            next="FINISH",
            reason="The approved request was completed by Operations.",
        )
    elif state.get("approved") is False:
        decision = Decision(
            next="FINISH",
            reason="The rejected request was handled by Decline.",
        )
    elif any(
        word in lowered
        for word in (
            "price",
            "cost",
            "battery",
            "service",
            "vehicle",
            "ev ",
            "charging",
            "maintenance",
            "range",
        )
    ):
        decision = Decision(
            next="sales",
            reason="The request is a customer EV or service question.",
        )
    else:
        try:
            decision = decision_llm.invoke(
                "Choose one fixed route for this VoltCare AI request.\n"
                "Use marketing only for Owner: requests.\n"
                "Use sales for customer questions or service requests.\n"
                "Use FINISH only when no agent is needed.\n"
                f"Customer message: {message}"
            )
        except Exception:
            decision = Decision(
                next="sales",
                reason="Safe fallback routed the request to Sales & Support.",
            )

    print(f"[Supervisor] next={decision.next}")
    return {"next": decision.next}


workflow = StateGraph(TeamState)

workflow.add_node("supervisor", supervisor)
workflow.add_node("marketing", marketing_agent)
workflow.add_node("sales", sales_support_agent)
workflow.add_node("owner_approval", owner_approval_agent)
workflow.add_node("operations", operations_agent)
workflow.add_node("decline", decline_agent)

workflow.add_edge(START, "supervisor")


def supervisor_route(state: TeamState):
    return state["next"]


workflow.add_conditional_edges(
    "supervisor",
    supervisor_route,
    {
        "marketing": "marketing",
        "sales": "sales",
        "operations": "owner_approval",
        "FINISH": END,
    },
)

workflow.add_edge("marketing", "supervisor")
workflow.add_edge("sales", "supervisor")


def approval_route(state: TeamState):
    if state.get("approved"):
        return "operations"
    return "decline"


workflow.add_conditional_edges(
    "owner_approval",
    approval_route,
    {
        "operations": "operations",
        "decline": "decline",
    },
)

workflow.add_edge("operations", "supervisor")
workflow.add_edge("decline", "supervisor")

team_graph = workflow.compile(checkpointer=InMemorySaver())
