sales_support_role = """
You are the Sales and Support role of VoltCare AI.

Your responsibilities:
- Understand customer enquiries.
- Answer vehicle service questions.
- Collect customer and vehicle details.
- Prepare structured service requests.
"""

operations_role = """
You are the Operations role of VoltCare AI.

Your responsibilities:
- Receive owner-approved service requests.
- Record customer and vehicle information.
- Maintain service request records.
- Support service centre operations.
"""

from pydantic import BaseModel, Field
from typing import TypedDict

from dotenv import load_dotenv
from langchain_groq import ChatGroq

from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from langgraph.checkpoint.memory import InMemorySaver

from tools import SERVICE_CATALOGUE, save_service_request

class ServiceRequest(BaseModel):

    customer_name: str = Field(
        description="Customer's full name"
    )

    contact_number: str = Field(
        description="Customer's contact number"
    )

    vehicle_model: str = Field(
        description="Vehicle brand and model"
    )

    service_type: str = Field(
        description="Requested vehicle service"
    )

    preferred_date: str = Field(
        description="Customer's preferred service date"
    )

    issue_description: str = Field(
        description="Description of the vehicle issue"
    )
# Load environment variables
load_dotenv()

# Initialize Groq LLM
llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0.2,
    max_retries=3
)

# Structured output using Pydantic
structured_llm = llm.with_structured_output(
    ServiceRequest,
    method="json_mode"
)

# Data shared between workflow nodes

class VoltCareState(TypedDict, total=False):
    message: str
    request: dict
    approved: bool
    reply: str

def sales_support(state: VoltCareState):

    print("\nSales & Support is processing the enquiry...")

    request = structured_llm.invoke(
    f"""
    {sales_support_role}

    Extract all six fields from the customer's message.

    Return valid JSON matching this schema:
    {ServiceRequest.model_json_schema()}

    Do not invent missing information.
    If information is missing, use an empty string.

    Customer message:
    {state['message']}
    """
)

    request_data = request.model_dump()

    # Check whether the requested service exists
    service_type = request_data["service_type"].strip().lower()

    if service_type not in SERVICE_CATALOGUE:
        raise ValueError(
            f"Unsupported service: {service_type}. "
            f"Available services: {list(SERVICE_CATALOGUE.keys())}"
        )

    request_data["service_type"] = service_type

    # Add estimated price and pending status
    request_data["estimated_cost"] = SERVICE_CATALOGUE[service_type]
    request_data["status"] = "PENDING_APPROVAL"

    return {
        "request": request_data,
        "reply": "Service request prepared successfully."
    }
def owner_approval(state: VoltCareState):

    request = state["request"]

    # Pause workflow and request owner's decision
    answer = interrupt({
        "message": "Owner approval is required.",
        "request": request
    })

    approved = str(answer).strip().lower() in ["yes", "y"]

    return {
        "approved": approved
    }
def operations(state: VoltCareState):

    print("\nOperations is processing the approved request...")

    request = dict(state["request"])

    # Update status only after owner approval
    request["status"] = "OWNER_APPROVED"

    # Save the approved request
    save_service_request(request)

    return {
        "reply": (
            "The service request has been approved "
            "and successfully recorded by VoltCare AI. "
            "The service centre must still verify an "
            "available appointment slot."
        )
    }

def decline(state: VoltCareState):

    return {
        "reply": (
            "The service request was declined by the owner. "
            "It has not been saved."
        )
    }
# Create the workflow
workflow = StateGraph(VoltCareState)

# Register the four nodes
workflow.add_node("sales_support", sales_support)
workflow.add_node("owner_approval", owner_approval)
workflow.add_node("operations", operations)
workflow.add_node("decline", decline)

# Define workflow connections
workflow.add_edge(START, "sales_support")

workflow.add_edge("sales_support", "owner_approval")

# Route based on owner decision
def after_approval(state: VoltCareState):

    if state["approved"]:
        return "operations"

    return "decline"


workflow.add_conditional_edges(
    "owner_approval",
    after_approval,
    {
        "operations": "operations",
        "decline": "decline"
    }
)

workflow.add_edge("operations", END)
workflow.add_edge("decline", END)

# Compile with an in-memory checkpointer
graph = workflow.compile(
    checkpointer=InMemorySaver()
)

print("VoltCare AI approval workflow is ready!")