import logging
from uuid import uuid4

import streamlit as st

from customer_graph import create_customer_graph
from storage import SQLiteStorage
from tools import get_structured_services

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("voltcare.customer")


@st.cache_resource
def get_app_components():
    storage = SQLiteStorage()
    return storage, create_customer_graph(storage)


storage, customer_graph = get_app_components()

INTENTS = {
    "Ask a question (FAQ)": "faq",
    "Check services and sample prices": "service",
    "Submit a service enquiry": "enquiry",
    "Request an appointment": "booking",
    "Raise a complaint": "complaint",
}

st.set_page_config(page_title="VoltCare AI", page_icon="🔧")
st.title("VoltCare AI")
st.caption("Automotive and EV service information and request assistant")
st.warning(
    "Service prices and appointment slots are local demonstration data. "
    "They are not verified business quotations or live availability."
)

task_label = st.selectbox("How can we help?", list(INTENTS))
intent = INTENTS[task_label]
request_data = {}

with st.form("customer_request"):
    message = ""

    if intent == "faq":
        message = st.text_area("Your question")

    if intent == "service":
        category = st.selectbox("Vehicle category", ["conventional", "electric"])
        services = get_structured_services(category)
        service = st.selectbox(
            "Service",
            services,
            format_func=lambda item: (
                f"{item['service_name']} - sample Rs. {item['estimated_price']}"
            ),
        )
        request_data = {
            "vehicle_category": category,
            "service_id": service["service_id"],
        }

    if intent in ("enquiry", "booking", "complaint"):
        vehicle_category = st.selectbox(
            "Vehicle category",
            ["conventional", "electric"],
        )
        fuel_type = None
        if vehicle_category == "conventional":
            fuel_type = st.selectbox("Fuel type", ["petrol", "diesel"])
        customer_name = st.text_input("Customer name")
        contact_number = st.text_input(
            "Contact number",
            help="Enter 10 digits. It is stored for request handling and is not logged.",
        )
        make = st.text_input("Vehicle brand")
        model = st.text_input("Vehicle model")
        request_data = {
            "customer_name": customer_name,
            "contact_number": contact_number,
            "vehicle_category": vehicle_category,
            "fuel_type": fuel_type,
            "make": make,
            "model": model,
        }

        if intent in ("enquiry", "booking"):
            services = get_structured_services(vehicle_category)
            service = st.selectbox(
                "Requested service",
                services,
                format_func=lambda item: (
                    f"{item['service_name']} - sample Rs. {item['estimated_price']}"
                ),
            )
            request_data["service_id"] = service["service_id"]

        if intent == "booking":
            slots = storage.get_available_slots()
            if slots:
                slot = st.selectbox(
                    "Configured demonstration slot",
                    slots,
                    format_func=lambda item: (
                        f"{item['starts_at']} ({item['slot_id']})"
                    ),
                )
                request_data["slot_id"] = slot["slot_id"]
            else:
                st.info("No configured appointment slots are currently available.")

        if intent == "complaint":
            request_data["complaint_description"] = st.text_area(
                "Complaint description"
            )
            request_data["escalate_to_manager"] = st.checkbox(
                "Mark for service-manager escalation"
            )

    can_submit = (
        bool(message.strip())
        if intent == "faq"
        else intent != "booking" or bool(storage.get_available_slots())
    )
    submitted = st.form_submit_button(
        "Submit",
        disabled=not can_submit,
    )

if submitted:
    payload = {
        "message": message,
        "conversation_id": str(uuid4()),
        "requested_intent": intent,
        "request_data": request_data,
    }
    try:
        result = customer_graph.invoke(payload, config={"recursion_limit": 15})
    except Exception as error:
        logger.error("Request processing failed (%s).", type(error).__name__)
        st.error(
            "We could not process this request. Please review the information "
            "and try again. No contact details were written to the application log."
        )
    else:
        response = result.get(
            "agent_response",
            "The workflow completed without a response.",
        )
        if result.get("execution_status") == "needs_input":
            st.warning(response)
        else:
            st.success(response)
