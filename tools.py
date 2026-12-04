
import csv
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
STRUCTURED_CATALOGUE_PATH = PROJECT_ROOT / "config" / "service_catalogue.json"

# VoltCare service catalogue
SERVICE_CATALOGUE = {
    "general servicing": 1500,
    "battery check": 800,
    "tyre check": 300
}


# EV frequently asked questions
EV_FAQS = {
    "battery life": "EV batteries generally last several years. Battery health depends on usage and maintenance.",
    "charging": "Use a compatible charger and follow the vehicle manufacturer's charging guidelines.",
    "battery range": "Driving conditions, temperature, speed and battery health can affect EV range.",
    "maintenance": "EV maintenance includes battery checks, tyre checks, brake inspections and general servicing."
}

AUTOMOTIVE_FAQS = {
    "oil change": (
        "Oil change intervals vary by vehicle and engine. Follow the "
        "manufacturer's maintenance schedule in the owner's manual."
    ),
    "conventional maintenance": (
        "For petrol and diesel vehicles, follow the manufacturer's scheduled "
        "maintenance recommendations for the exact make and model."
    ),
}


# Get service price
def get_service_price(service_type):
    service_type = service_type.lower()

    if service_type in SERVICE_CATALOGUE:
        return f"{service_type.title()} costs approximately Rs. {SERVICE_CATALOGUE[service_type]}."

    return "Service price is not available."


# Search EV FAQs
def search_faq(question):
    question = question.lower()

    knowledge = {**EV_FAQS, **AUTOMOTIVE_FAQS}
    for keyword, answer in sorted(
        knowledge.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    ):
        if keyword in question:
            return answer

    return "Sorry, I don't have an answer for that question."


# Get available services
def get_services():
    return SERVICE_CATALOGUE


def get_structured_services(vehicle_category=None):
    with STRUCTURED_CATALOGUE_PATH.open(encoding="utf-8") as file:
        catalogue = json.load(file)

    services = catalogue["services"]
    if vehicle_category is None:
        return services
    return [
        service
        for service in services
        if service["vehicle_category"] == vehicle_category
    ]


def get_structured_service(service_id):
    for service in get_structured_services():
        if service["service_id"] == service_id:
            return service
    return None


# Save approved service requests
def save_service_request(request, approved=None):

    if approved is None:
        approved = request.get("approved")

    if approved is True:
        explicit_approval = True
    elif approved is None and request.get("status") == "OWNER_APPROVED":
        # Legacy Day 7 compatibility: graph.py marks status only after approval.
        explicit_approval = True
    else:
        explicit_approval = False

    if not explicit_approval:
        print("Service request was not saved: owner approval is required.")
        return False

    data_folder = Path("data")
    data_folder.mkdir(exist_ok=True)

    file_path = data_folder / "service_requests.csv"

    fieldnames = [
        "customer_name",
        "contact_number",
        "vehicle_model",
        "service_type",
        "preferred_date",
        "issue_description",
        "estimated_cost",
        "status"
    ]

    file_exists = file_path.exists()

    with open(file_path, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
            extrasaction="ignore"
        )

        if not file_exists:
            writer.writeheader()

        writer.writerow(request)

    print("Service request saved successfully!")
    return True
