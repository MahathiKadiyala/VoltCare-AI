from __future__ import annotations

import os
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient


@unittest.skipUnless(
    os.environ.get("VOLTCARE_TEST_DATABASE_URL"),
    "Set VOLTCARE_TEST_DATABASE_URL to an isolated PostgreSQL test DB.",
)
class OwnerAssistantQATests(unittest.TestCase):
    def test_owner_assistant_requires_auth(self) -> None:
        from backend.main import app

        with TestClient(app) as client:
            res = client.post(
                "/api/owner/assistant",
                json={"message": "Show pending bookings."},
                headers={"Origin": "http://localhost:5173"},
            )
            self.assertEqual(res.status_code, 401)

    def test_owner_assistant_unit_queries_and_unavailable_fallback(self) -> None:
        from backend.owner_assistant import handle_owner_assistant_message

        fake_storage = type(
            "FakeStorage",
            (),
            {
                "dashboard_counts": lambda _s: {
                    "pending_enquiries": 1,
                    "pending_service_requests": 0,
                    "pending_booking_proposals": 1,
                    "open_complaints": 1,
                },
                "list_booking_proposals": lambda _s: [
                    {
                        "id": uuid4(),
                        "reference": "BP-TEST-001",
                        "status": "PENDING_OWNER_APPROVAL",
                        "customer_name": "Alex Demo",
                        "vehicle_make": "Tata",
                        "vehicle_model": "Nexon EV",
                        "service_name": "Battery check",
                        "service_code": "EV-BATTERY",
                        "requested_start_at": None,
                    }
                ],
                "list_enquiries": lambda _s: [],
                "list_complaints": lambda _s: [],
                "list_services": lambda _s: [],
                "list_slots": lambda _s: [],
                "list_bookings": lambda _s: [],
            },
        )()

        greeting = handle_owner_assistant_message("Hello", fake_storage)
        self.assertEqual(greeting.intent, "greeting")

        unavailable = handle_owner_assistant_message("What is your warranty policy?", fake_storage)
        self.assertEqual(unavailable.reply, "Sorry, this information is not provided.")

        irrelevant = handle_owner_assistant_message("Tell me a joke", fake_storage)
        self.assertEqual(irrelevant.reply, "Sorry, this information is not provided.")

        proposal = handle_owner_assistant_message("Approve BP-TEST-001", fake_storage)
        self.assertIsNotNone(proposal.proposed_action)
        self.assertEqual(proposal.proposed_action.method, "POST")
        self.assertEqual(proposal.proposed_action.payload, {"decision": "APPROVED"})


if __name__ == "__main__":
    unittest.main()
