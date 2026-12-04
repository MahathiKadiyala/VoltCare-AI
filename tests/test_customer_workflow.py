import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from customer_graph import _classify, create_customer_graph
from specialists.models import EnquirySubmission, IntentDecision
from storage import SQLiteStorage
from tools import get_structured_services, save_service_request


class CustomerWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        slots_path = self.temp_path / "slots.json"
        slots_path.write_text(
            json.dumps(
                {
                    "slots": [
                        {
                            "slot_id": "TEST-1",
                            "starts_at": "2030-01-01T10:00:00+05:30",
                            "status": "available",
                            "is_sample": True,
                        },
                        {
                            "slot_id": "PAST-1",
                            "starts_at": "2000-01-01T10:00:00+05:30",
                            "status": "available",
                            "is_sample": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        self.storage = SQLiteStorage(
            self.temp_path / "workflow.sqlite3",
            slots_path,
        )
        self.graph = create_customer_graph(self.storage)

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def conventional_details():
        return {
            "customer_name": "Test Customer",
            "contact_number": "9876500000",
            "vehicle_category": "conventional",
            "fuel_type": "petrol",
            "make": "Tata",
            "model": "Altroz",
            "service_id": "CONV-GEN",
        }

    @staticmethod
    def electric_details():
        return {
            "customer_name": "Test EV Customer",
            "contact_number": "9876500001",
            "vehicle_category": "electric",
            "fuel_type": None,
            "make": "Tata",
            "model": "Nexon EV",
            "service_id": "EV-BATTERY",
        }

    def test_faq_uses_known_data_and_does_not_invent(self):
        known = self.graph.invoke(
            {"requested_intent": "faq", "message": "battery life"}
        )
        unknown = self.graph.invoke(
            {"requested_intent": "faq", "message": "warranty policy"}
        )
        self.assertIn("batteries generally last", known["agent_response"])
        self.assertIn("don't have verified information", unknown["agent_response"])

    def test_service_catalogue_covers_both_vehicle_categories(self):
        conventional = get_structured_services("conventional")
        electric = get_structured_services("electric")
        self.assertTrue(conventional)
        self.assertTrue(electric)
        self.assertTrue(all(item["is_sample"] for item in conventional + electric))

    def test_service_intent_routes_to_service_agent(self):
        result = self.graph.invoke(
            {
                "message": "What is the battery check price?",
                "request_data": {"vehicle_category": "electric"},
            }
        )
        self.assertEqual(result["intent"], "service")
        self.assertEqual(result["agent"], "service")
        self.assertIn("sample estimate", result["agent_response"].lower())

    @patch.dict(os.environ, {"GROQ_API_KEY": "test-key-not-used"})
    @patch("customer_graph.ChatGroq")
    def test_ambiguous_intent_redacts_contact_data_before_groq(self, chat_groq):
        runnable = Mock()
        runnable.with_structured_output.return_value = runnable
        runnable.invoke.return_value = IntentDecision(intent="faq")
        chat_groq.return_value = runnable

        _classify(
            {
                "message": (
                    "Please classify my message. Phone 9876543210 "
                    "or email driver@example.test"
                )
            }
        )

        prompt = runnable.invoke.call_args.args[0]
        self.assertNotIn("9876543210", prompt)
        self.assertNotIn("driver@example.test", prompt)
        self.assertIn("[REDACTED PHONE]", prompt)
        self.assertIn("[REDACTED EMAIL]", prompt)

    def test_enquiry_is_validated_and_saved_to_isolated_database(self):
        details = self.conventional_details()
        result = self.graph.invoke(
            {
                "requested_intent": "enquiry",
                "request_data": details,
            }
        )
        self.assertEqual(result["execution_status"], "completed")
        self.assertTrue(result["enquiry_id"])
        with self.storage._connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM enquiries").fetchone()[0]
        self.assertEqual(count, 1)

    def test_invalid_enquiry_is_not_saved(self):
        details = self.electric_details()
        details["contact_number"] = "not-a-number"
        result = self.graph.invoke(
            {"requested_intent": "enquiry", "request_data": details}
        )
        self.assertEqual(result["execution_status"], "needs_input")
        with self.storage._connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM enquiries").fetchone()[0]
        self.assertEqual(count, 0)

    def test_booking_reserves_one_configured_slot_and_prevents_duplicate(self):
        details = self.electric_details()
        details.update({"service_id": "EV-BATTERY", "slot_id": "TEST-1"})
        first = self.graph.invoke(
            {"requested_intent": "booking", "request_data": details}
        )
        second = self.graph.invoke(
            {"requested_intent": "booking", "request_data": details}
        )
        self.assertEqual(first["execution_status"], "completed")
        self.assertIn("successfully reserved", first["agent_response"])
        self.assertEqual(second["execution_status"], "needs_input")
        with self.storage._connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        self.assertEqual(count, 1)

    def test_unavailable_slot_is_not_booked(self):
        details = self.electric_details()
        details.update({"service_id": "EV-BATTERY", "slot_id": "UNKNOWN"})
        result = self.graph.invoke(
            {"requested_intent": "booking", "request_data": details}
        )
        self.assertEqual(result["execution_status"], "needs_input")
        with self.storage._connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        self.assertEqual(count, 0)

    def test_expired_slot_is_not_available_or_bookable(self):
        self.assertNotIn(
            "PAST-1",
            [slot["slot_id"] for slot in self.storage.get_available_slots()],
        )
        details = self.electric_details()
        details.update({"service_id": "EV-BATTERY", "slot_id": "PAST-1"})
        result = self.graph.invoke(
            {"requested_intent": "booking", "request_data": details}
        )
        self.assertEqual(result["execution_status"], "needs_input")
        with self.storage._connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        self.assertEqual(count, 0)

    def test_complaint_is_recorded_and_escalation_is_not_claimed_as_notification(self):
        details = self.electric_details()
        details.update(
            {
                "complaint_description": "Charging problem not resolved",
                "escalate_to_manager": True,
            }
        )
        result = self.graph.invoke(
            {"requested_intent": "complaint", "request_data": details}
        )
        self.assertEqual(result["execution_status"], "completed")
        self.assertIn("notified", result["agent_response"])
        with self.storage._connection() as connection:
            row = connection.execute(
                "SELECT status FROM complaints"
            ).fetchone()
        self.assertEqual(row["status"], "ESCALATED")

    def test_pydantic_vehicle_validation_rejects_missing_fuel(self):
        details = self.conventional_details()
        details.pop("service_id")
        details["fuel_type"] = None
        with self.assertRaises(ValueError):
            EnquirySubmission.model_validate(details)

    def test_day7_approved_csv_compatibility_is_isolated(self):
        request = {
            "customer_name": "Synthetic Day 7 Test",
            "contact_number": "9876500002",
            "vehicle_model": "Tata Nexon EV",
            "service_type": "battery check",
            "preferred_date": "2030-01-02",
            "issue_description": "Synthetic regression case",
            "estimated_cost": 800,
            "status": "OWNER_APPROVED",
        }
        original_directory = Path.cwd()
        try:
            os.chdir(self.temp_path)
            self.assertTrue(save_service_request(request))
            csv_path = self.temp_path / "data" / "service_requests.csv"
            self.assertEqual(len(csv_path.read_text(encoding="utf-8").splitlines()), 2)
        finally:
            os.chdir(original_directory)


if __name__ == "__main__":
    unittest.main()
