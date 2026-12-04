from __future__ import annotations

import os
import re
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from pydantic import ValidationError
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.orm import sessionmaker

from backend.schemas import BookingRequestCreate, ComplaintCreate, EnquiryCreate
from persistence.models import (
    AgentActivity,
    AppointmentSlot,
    Base,
    Booking,
    BookingProposal,
    Complaint,
    Customer,
    CustomerVehicle,
    Enquiry,
    Service,
    ServiceRequest,
)
from persistence.postgres_storage import (
    BookingProposalConflictError,
    PostgresStorage,
)
from specialists.booking_agent import handle_booking
from specialists.contracts import (
    AgentActivityRecord,
    CustomerConversationContext,
    ServiceQuery,
)
from specialists.faq_agent import handle_faq
from specialists.postgres_tools import PostgresAgentTools
from storage import SQLiteStorage


def customer_fields() -> dict[str, object]:
    return {
        "customer_name": "Synthetic Agent Test",
        "contact_number": "5555551234",
        "contact_email": "agent-test@example.test",
        "vehicle_category": "electric",
        "fuel_type": None,
        "make": "Synthetic",
        "model": "Test EV",
    }


def enquiry_payload() -> dict[str, object]:
    return {
        **customer_fields(),
        "service_code": "TEST-EV",
        "issue_description": "Synthetic battery inspection request.",
    }


def booking_payload() -> dict[str, object]:
    return {
        **customer_fields(),
        "service_code": "TEST-EV",
        "issue_description": "Synthetic battery inspection request.",
        "requested_start_at": datetime.now(timezone.utc) + timedelta(days=1),
    }


def complaint_payload() -> dict[str, object]:
    return {
        **customer_fields(),
        "category": "VEHICLE_ISSUE",
        "description": "Synthetic charging concern for testing.",
    }


class PostgresAgentToolsUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = Mock(spec=PostgresStorage)
        self.tools = PostgresAgentTools(self.storage)

    def test_service_agent_receives_only_configured_postgresql_services(self) -> None:
        self.storage.list_services.return_value = [
            {
                "id": uuid.uuid4(),
                "service_code": "TEST-EV",
                "name": "Synthetic EV check",
                "vehicle_category": "electric",
                "description": "Configured sample service.",
                "estimated_price_minor": 42000,
                "currency": "INR",
                "is_sample": True,
                "configuration_source": "SAMPLE",
                "is_active": True,
            },
            {
                "id": uuid.uuid4(),
                "service_code": "TEST-CONV",
                "name": "Synthetic conventional check",
                "vehicle_category": "conventional",
                "description": "Another configured service.",
                "estimated_price_minor": 51000,
                "currency": "INR",
                "is_sample": False,
                "configuration_source": "BUSINESS",
                "is_active": True,
            },
        ]

        services = self.tools.list_configured_services(
            ServiceQuery(vehicle_category="electric")
        )

        self.storage.list_services.assert_called_once_with(active_only=True)
        self.assertEqual([item.service_code for item in services], ["TEST-EV"])
        self.assertEqual(services[0].estimated_price_minor, 42000)

    def test_enquiry_agent_delegates_validated_request_and_returns_public_references(self) -> None:
        self.storage.submit_enquiry.return_value = {
            "enquiry_reference": "ENQ-SYNTHETIC",
            "service_request_reference": "SR-SYNTHETIC",
            "status": "PENDING_REVIEW",
            "estimated_price_minor": 42000,
            "currency": "INR",
            "estimate_is_sample": True,
        }

        result = self.tools.create_enquiry(enquiry_payload())

        self.storage.submit_enquiry.assert_called_once()
        self.assertEqual(result.reference, "ENQ-SYNTHETIC")
        self.assertEqual(result.service_request_reference, "SR-SYNTHETIC")
        self.assertTrue(result.estimate_is_sample)

    def test_booking_agent_creates_an_unconfirmed_owner_approval_reference(self) -> None:
        proposed_start = datetime.now(timezone.utc) + timedelta(days=4)
        self.storage.submit_booking_request.return_value = {
            "booking_reference": "BP-SYNTHETIC",
            "service_request_reference": "SR-SYNTHETIC",
            "status": "PENDING_OWNER_APPROVAL",
            "proposed_slot_starts_at": proposed_start,
            "is_sample_slot": True,
            "is_sample_estimate": True,
        }
        payload = booking_payload()
        payload["issue_description"] = "Brake failure requires urgent inspection."

        result = self.tools.propose_booking(payload)

        self.storage.submit_booking_request.assert_called_once()
        self.assertEqual(
            self.storage.submit_booking_request.call_args.kwargs["priority_category"],
            "CRITICAL",
        )
        self.assertFalse(result.confirmed)
        self.assertEqual(result.status, "PENDING_OWNER_APPROVAL")
        self.assertEqual(result.proposal_reference, "BP-SYNTHETIC")

    def test_booking_agent_explains_existing_conversation_proposal(self) -> None:
        tools = Mock()
        tools.propose_booking.side_effect = BookingProposalConflictError(
            "A booking proposal already exists for this conversation."
        )

        result = handle_booking(
            booking_payload(),
            postgres_tools=tools,
            graph_thread_id="voltcare:customer:" + uuid.uuid4().hex,
        )

        self.assertEqual(result["execution_status"], "needs_input")
        self.assertIn("Start a new conversation", result["agent_response"])

    def test_complaint_agent_delegates_validated_request(self) -> None:
        self.storage.submit_complaint.return_value = {
            "reference": "CMP-SYNTHETIC",
            "status": "OPEN",
        }

        result = self.tools.create_complaint(complaint_payload())

        self.storage.submit_complaint.assert_called_once()
        self.assertEqual(result.reference, "CMP-SYNTHETIC")
        self.assertEqual(result.status, "OPEN")

    def test_incomplete_or_invalid_customer_data_is_rejected_before_storage(self) -> None:
        invalid_enquiry = enquiry_payload()
        invalid_enquiry["contact_number"] = "not-a-phone"
        incomplete_booking = booking_payload()
        incomplete_booking.pop("issue_description")
        incomplete_complaint = complaint_payload()
        incomplete_complaint.pop("description")

        with self.assertRaises(ValidationError):
            self.tools.create_enquiry(invalid_enquiry)
        with self.assertRaises(ValidationError):
            self.tools.propose_booking(incomplete_booking)
        with self.assertRaises(ValidationError):
            self.tools.create_complaint(incomplete_complaint)

        self.storage.submit_enquiry.assert_not_called()
        self.storage.submit_booking_request.assert_not_called()
        self.storage.submit_complaint.assert_not_called()

    def test_conversation_context_rejects_mismatched_or_multiple_payloads(self) -> None:
        with self.assertRaises(ValidationError):
            CustomerConversationContext(
                requested_intent="booking",
                enquiry=EnquiryCreate.model_validate(enquiry_payload()),
            )
        with self.assertRaises(ValidationError):
            CustomerConversationContext(
                enquiry=EnquiryCreate.model_validate(enquiry_payload()),
                complaint=ComplaintCreate.model_validate(complaint_payload()),
            )

    def test_faq_answers_known_configured_service_and_paraphrase(self) -> None:
        self.storage.list_services.return_value = [
            {
                "id": uuid.uuid4(),
                "service_code": "TEST-EV",
                "name": "Synthetic EV battery health check",
                "vehicle_category": "electric",
                "description": "Configured battery inspection.",
                "estimated_price_minor": 42000,
                "currency": "INR",
                "is_sample": True,
                "configuration_source": "SAMPLE",
                "is_active": True,
            },
            {
                "id": uuid.uuid4(),
                "service_code": "TEST-TYRE",
                "name": "Synthetic tyre inspection",
                "vehicle_category": "conventional",
                "description": "Configured tyre inspection.",
                "estimated_price_minor": 51000,
                "currency": "INR",
                "is_sample": False,
                "configuration_source": "BUSINESS",
                "is_active": True,
            },
        ]

        known = handle_faq("What EV battery checks do you offer?", postgres_tools=self.tools)
        paraphrased = handle_faq("Can you check the health of an electric battery?", postgres_tools=self.tools)

        self.assertIn("Synthetic EV battery health check", known["agent_response"])
        self.assertIn("INR 420.00", known["agent_response"])
        self.assertIn("sample estimate", known["agent_response"])
        self.assertIn("Synthetic EV battery health check", paraphrased["agent_response"])
        self.assertNotIn("Synthetic tyre inspection", paraphrased["agent_response"])

    def test_faq_does_not_invent_policy_or_unknown_information(self) -> None:
        self.storage.list_services.return_value = []

        for question in (
            "What are your opening hours?",
            "What is the cancellation policy?",
            "Where is the service centre?",
            "Do you have a warranty?",
            "Tell me about an unrelated topic.",
        ):
            result = handle_faq(question, postgres_tools=self.tools)
            self.assertEqual(result["execution_status"], "failed")
            self.assertIn("don't have verified information", result["agent_response"])
            self.assertNotIn("Please contact the service centre", result["agent_response"])
        self.storage.list_services.assert_called()

    def test_faq_explains_verified_booking_workflow(self) -> None:
        self.storage.list_services.return_value = []

        result = handle_faq("How does booking confirmation work?", postgres_tools=self.tools)

        self.assertEqual(result["execution_status"], "completed")
        self.assertIn("not a confirmed appointment", result["agent_response"])
        self.assertIn("owner must approve", result["agent_response"])

    def test_faq_explains_verified_assistant_workflow_and_paraphrase(self) -> None:
        self.storage.list_services.return_value = []

        known = handle_faq("How does the VoltCare assistant work?", postgres_tools=self.tools)
        paraphrased = handle_faq("What can this support assistant help me with?", postgres_tools=self.tools)

        self.assertEqual(known["execution_status"], "completed")
        self.assertIn("routes requests to the appropriate specialist", known["agent_response"])
        self.assertIn("routes requests to the appropriate specialist", paraphrased["agent_response"])

    def test_faq_reports_missing_configured_service_information(self) -> None:
        self.storage.list_services.return_value = []

        result = handle_faq("What vehicle services and prices are available?", postgres_tools=self.tools)

        self.assertEqual(result["execution_status"], "completed")
        self.assertIn("No active services are configured", result["agent_response"])

    def test_legacy_sqlite_adapter_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            slots = root / "slots.json"
            slots.write_text('{"slots": []}', encoding="utf-8")
            legacy_storage = SQLiteStorage(root / "legacy.sqlite3", slots)
            with self.assertRaises(TypeError):
                PostgresAgentTools(legacy_storage)  # type: ignore[arg-type]

    def test_activity_contract_contains_no_customer_content_fields(self) -> None:
        record = AgentActivityRecord(
            conversation_id=uuid.uuid4(),
            agent_name="enquiry",
            intent="enquiry",
            execution_status="COMPLETED",
            duration_ms=12,
        )
        self.assertNotIn("contact_number", record.model_dump())
        self.assertNotIn("message", record.model_dump())


class PostgresAgentToolsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        test_url = os.getenv("VOLTCARE_TEST_DATABASE_URL")
        if not test_url:
            raise unittest.SkipTest(
                "Set VOLTCARE_TEST_DATABASE_URL to an isolated PostgreSQL test DB."
            )

        database_name = test_url.rsplit("/", 1)[-1].split("?", 1)[0]
        if not re.fullmatch(r"voltcare_stage1_test_[a-z0-9_]+", database_name):
            raise RuntimeError(
                "Agent-tool tests require an isolated database named "
                "voltcare_stage1_test_<suffix>."
            )

        cls.admin_engine = create_engine(
            test_url,
            pool_pre_ping=True,
            hide_parameters=True,
        )
        cls.schema = "vc_agent_test_" + uuid.uuid4().hex
        with cls.admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{cls.schema}"'))
        cls.engine = create_engine(
            test_url,
            connect_args={"options": f"-csearch_path={cls.schema}"},
            pool_pre_ping=True,
            hide_parameters=True,
        )
        Base.metadata.create_all(cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls.storage = PostgresStorage(cls.session_factory)
        cls.tools = PostgresAgentTools(cls.storage)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "engine", None) is not None:
            Base.metadata.drop_all(cls.engine)
            cls.engine.dispose()
        if getattr(cls, "admin_engine", None) is not None:
            with cls.admin_engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{cls.schema}"'))
            cls.admin_engine.dispose()

    def setUp(self) -> None:
        with self.session_factory.begin() as session:
            for table in reversed(Base.metadata.sorted_tables):
                session.execute(delete(table))
            service = Service(
                service_code="TEST-EV",
                name="Synthetic EV check",
                vehicle_category="electric",
                description="Synthetic service configuration.",
                estimated_price_minor=42000,
                currency="INR",
                configuration_source="SAMPLE",
                is_sample=True,
            )
            session.add(service)
            session.flush()
            now = datetime.now(timezone.utc)
            session.add(
                AppointmentSlot(
                    slot_code="TEST-EV-SLOT",
                    service_id=service.id,
                    vehicle_category="electric",
                    starts_at=now + timedelta(days=4),
                    ends_at=now + timedelta(days=4, hours=1),
                    is_enabled=True,
                    configuration_source="SAMPLE",
                    is_sample=True,
                )
            )

    def test_service_retrieval_uses_postgresql_catalogue(self) -> None:
        services = self.tools.list_configured_services(
            ServiceQuery(service_code="TEST-EV", vehicle_category="electric")
        )
        self.assertEqual(len(services), 1)
        self.assertEqual(services[0].estimated_price_minor, 42000)
        self.assertTrue(services[0].is_sample)

    def test_enquiry_is_persisted_through_postgresql(self) -> None:
        result = self.tools.create_enquiry(enquiry_payload())
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Enquiry)), 1)
            self.assertEqual(
                session.scalar(select(func.count()).select_from(ServiceRequest)),
                1,
            )
            self.assertEqual(session.scalar(select(func.count()).select_from(Customer)), 1)
            self.assertEqual(
                session.scalar(select(func.count()).select_from(CustomerVehicle)),
                1,
            )
        self.assertEqual(result.status, "PENDING_REVIEW")

    def test_booking_tool_creates_proposal_without_reserving_or_confirming(self) -> None:
        result = self.tools.propose_booking(BookingRequestCreate.model_validate(booking_payload()))
        with self.session_factory() as session:
            proposal = session.scalar(select(BookingProposal))
            self.assertIsNotNone(proposal)
            self.assertIn(
                proposal.status,
                {"PENDING_OWNER_APPROVAL", "AWAITING_AVAILABILITY"},
            )
            self.assertEqual(session.scalar(select(func.count()).select_from(Booking)), 0)
            self.assertEqual(
                session.scalar(select(ServiceRequest).where(
                    ServiceRequest.id == proposal.service_request_id
                )).status,
                "PENDING_REVIEW",
            )
            self.assertEqual(proposal.public_reference, result.proposal_reference)
        self.assertFalse(result.confirmed)

    def test_complaint_is_persisted_open_for_owner_review(self) -> None:
        result = self.tools.create_complaint(ComplaintCreate.model_validate(complaint_payload()))
        with self.session_factory() as session:
            complaint = session.scalar(select(Complaint))
            self.assertIsNotNone(complaint)
            self.assertEqual(complaint.status, "OPEN")
            self.assertEqual(session.scalar(select(func.count()).select_from(Complaint)), 1)
        self.assertEqual(result.status, "OPEN")

    def test_activity_is_persisted_without_free_text_or_customer_fields(self) -> None:
        record = AgentActivityRecord(
            conversation_id=uuid.uuid4(),
            agent_name="booking",
            intent="booking",
            execution_status="COMPLETED",
            duration_ms=18,
        )
        activity_id = self.tools.record_activity(record)
        with self.session_factory() as session:
            activity = session.get(AgentActivity, activity_id)
            self.assertIsNotNone(activity)
            self.assertIsNone(activity.sanitized_summary)
            self.assertEqual(activity.metadata_json, {})


if __name__ == "__main__":
    unittest.main()
