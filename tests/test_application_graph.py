from __future__ import annotations

import os
import re
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from groq import APIError
from httpx import Request
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine, delete, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from backend.customer_graph import CustomerGraphRuntime, create_application_graph
from backend.core.security import hash_token
from backend.dependencies import get_customer_graph
from backend.main import create_app
from backend.outbox_worker import BookingDecisionOutboxWorker
from persistence.models import (
    AppointmentSlot,
    AgentActivity,
    Base,
    Booking,
    BookingProposal,
    Complaint,
    Enquiry,
    OutboxEvent,
    OwnerAccount,
    Service,
    ServiceRequest,
)
from persistence.postgres_storage import PostgresStorage
from specialists.postgres_tools import PostgresAgentTools
from storage import SQLiteStorage


def enquiry_payload() -> dict[str, object]:
    return {
        "customer_name": "Synthetic Graph Customer",
        "contact_number": "5555551234",
        "contact_email": "graph-test@example.test",
        "vehicle_category": "electric",
        "fuel_type": None,
        "make": "Synthetic",
        "model": "Test EV",
        "service_code": "GRAPH-EV",
        "issue_description": "Synthetic battery inspection request.",
    }


def booking_payload(slot_start: datetime) -> dict[str, object]:
    return {
        **enquiry_payload(),
        "requested_start_at": slot_start,
        "requested_end_at": slot_start + timedelta(hours=1),
    }


def complaint_payload() -> dict[str, object]:
    return {
        "customer_name": "Synthetic Graph Customer",
        "contact_number": "5555551234",
        "contact_email": "graph-test@example.test",
        "vehicle_category": "electric",
        "fuel_type": None,
        "make": "Synthetic",
        "model": "Test EV",
        "category": "VEHICLE_ISSUE",
        "description": "Synthetic charging concern for testing.",
    }


class ApplicationGraphPostgresTests(unittest.TestCase):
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
                "Application-graph tests require an isolated database named "
                "voltcare_stage1_test_<suffix>."
            )

        cls.admin_engine = create_engine(
            test_url,
            pool_pre_ping=True,
            hide_parameters=True,
        )
        cls.schema = "vc_graph_test_" + uuid.uuid4().hex
        cls.lifecycle_schema = "vc_graph_lifecycle_" + uuid.uuid4().hex
        with cls.admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{cls.schema}"'))
            connection.execute(text(f'CREATE SCHEMA "{cls.lifecycle_schema}"'))

        cls.schema_url = cls._url_with_schema(test_url, cls.schema)
        cls.lifecycle_url = cls._url_with_schema(test_url, cls.lifecycle_schema)
        cls.engine = create_engine(
            cls.schema_url,
            pool_pre_ping=True,
            hide_parameters=True,
        )
        Base.metadata.create_all(cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls.storage = PostgresStorage(cls.session_factory)
        cls.checkpoint_pool, cls.checkpointer = cls._create_checkpointer(cls.schema_url)
        cls.tools = PostgresAgentTools(cls.storage)

    @staticmethod
    def _url_with_schema(database_url: str, schema: str) -> str:
        return make_url(database_url).update_query_dict(
            {"options": f"-csearch_path={schema}"}
        ).render_as_string(hide_password=False)

    @staticmethod
    def _create_checkpointer(database_url: str):
        from backend.checkpointing import create_checkpoint_resources

        return create_checkpoint_resources(database_url)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "checkpoint_pool", None) is not None:
            cls.checkpoint_pool.close()
        if getattr(cls, "engine", None) is not None:
            Base.metadata.drop_all(cls.engine)
            cls.engine.dispose()
        if getattr(cls, "admin_engine", None) is not None:
            with cls.admin_engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{cls.schema}" CASCADE'))
                connection.execute(
                    text(f'DROP SCHEMA "{cls.lifecycle_schema}" CASCADE')
                )
            cls.admin_engine.dispose()

    def setUp(self) -> None:
        with self.session_factory.begin() as session:
            owner = OwnerAccount(
                email=f"graph-owner-{uuid.uuid4().hex}@example.test",
                password_hash="synthetic-test-hash",
                is_authorized=True,
            )
            for table in reversed(Base.metadata.sorted_tables):
                session.execute(delete(table))
            session.add(owner)
            service = Service(
                service_code="GRAPH-EV",
                name="Synthetic EV inspection",
                vehicle_category="electric",
                description="Configured synthetic inspection.",
                estimated_price_minor=42000,
                currency="INR",
                configuration_source="SAMPLE",
                is_sample=True,
            )
            session.add(service)
            session.flush()
            self.slot_start = datetime.now(timezone.utc) + timedelta(days=4)
            session.add(
                AppointmentSlot(
                    slot_code="GRAPH-EV-SLOT",
                    service_id=service.id,
                    vehicle_category="electric",
                    starts_at=self.slot_start,
                    ends_at=self.slot_start + timedelta(hours=1),
                    is_enabled=True,
                    configuration_source="SAMPLE",
                    is_sample=True,
                )
            )
            session.flush()
            self.owner_id = owner.id
        self.graph = create_application_graph(
            self.storage,
            checkpointer=self.checkpointer,
            tools=self.tools,
        )

    def test_checkpoint_setup_creates_checkpoint_tables(self) -> None:
        tables = set(inspect(self.engine).get_table_names())
        self.assertIn("checkpoints", tables)
        self.assertIn("checkpoint_blobs", tables)

    def test_same_conversation_restores_state_between_invocations(self) -> None:
        conversation_id = str(uuid.uuid4())
        first = self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "requested_intent": "faq",
                "message": "How does the verified warranty policy work?",
            }
        )
        second = self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "requested_intent": "faq",
                "message": "How does the verified charging policy work?",
            }
        )

        self.assertEqual(first["turn_count"], 1)
        self.assertEqual(second["turn_count"], 2)
        self.assertEqual(second["conversation_id"], conversation_id)
        self.assertNotIn("turn_summaries", second)
        self.assertNotIn("message", second)

    def test_different_conversations_have_isolated_checkpoint_state(self) -> None:
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        first = self.graph.invoke(
            {
                "conversation_id": first_id,
                "enquiry": enquiry_payload(),
                "message": "Please submit this enquiry.",
            }
        )
        second = self.graph.invoke(
            {
                "conversation_id": second_id,
                "message": "How does the warranty policy work?",
            }
        )

        self.assertEqual(first["turn_count"], 1)
        self.assertTrue(first["reference"])
        self.assertEqual(second["turn_count"], 1)
        self.assertEqual(second["conversation_id"], second_id)
        self.assertIsNone(second["reference"])
        self.assertNotIn(first["reference"], second["agent_response"])

    def test_state_survives_graph_runtime_recreation(self) -> None:
        conversation_id = str(uuid.uuid4())
        self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "requested_intent": "faq",
                "message": "How does the verified warranty policy work?",
            }
        )
        restarted_pool, restarted_checkpointer = self._create_checkpointer(
            self.schema_url
        )
        try:
            recreated_graph = create_application_graph(
                self.storage,
                checkpointer=restarted_checkpointer,
                tools=self.tools,
            )
            restored = recreated_graph.invoke(
                {
                    "conversation_id": conversation_id,
                    "requested_intent": "faq",
                    "message": "How does the verified charging policy work?",
                }
            )
            self.assertEqual(restored["turn_count"], 2)
        finally:
            restarted_pool.close()

    def test_conversation_id_is_uuid4_and_thread_id_is_derived(self) -> None:
        result = self.graph.invoke(
            {
                "requested_intent": "faq",
                "message": "How does the verified warranty policy work?",
            }
        )
        conversation_id = uuid.UUID(result["conversation_id"])

        self.assertEqual(conversation_id.version, 4)
        self.assertEqual(
            CustomerGraphRuntime.thread_id_for(conversation_id),
            f"voltcare:customer:{conversation_id.hex}",
        )
        with self.assertRaises(ValueError):
            self.graph.invoke(
                {
                    "conversation_id": "not-a-uuid",
                    "requested_intent": "faq",
                    "message": "How does the warranty work?",
                }
            )

    def test_checkpoint_does_not_store_customer_contact_or_full_message(self) -> None:
        conversation_id = str(uuid.uuid4())
        self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "enquiry": enquiry_payload(),
                "message": (
                    "Please submit this enquiry for Synthetic Graph Customer, "
                    "phone 5555551234."
                ),
            }
        )
        checkpoint = self.checkpointer.get_tuple(
            {
                "configurable": {
                    "thread_id": CustomerGraphRuntime.thread_id_for(conversation_id),
                    "checkpoint_ns": "",
                }
            }
        )
        self.assertIsNotNone(checkpoint)
        checkpoint_data = repr(checkpoint.checkpoint["channel_values"])
        self.assertNotIn("5555551234", checkpoint_data)
        self.assertNotIn("Synthetic Graph Customer", checkpoint_data)
        self.assertNotIn("Synthetic battery inspection request", checkpoint_data)

    def test_supervisor_routes_faq_and_reports_unconfigured_knowledge(self) -> None:
        result = self.graph.invoke(
            {"message": "How does the warranty policy work?"}
        )

        self.assertEqual(result["intent"], "faq")
        self.assertEqual(result["agent_name"], "faq")
        self.assertEqual(result["execution_status"], "failed")
        self.assertIn("don't have verified information", result["agent_response"])

    def test_supervisor_routes_service_to_configured_postgresql_catalogue(self) -> None:
        result = self.graph.invoke(
            {
                "message": "What is the battery inspection price?",
                "service_query": {"vehicle_category": "electric"},
            }
        )

        self.assertEqual(result["intent"], "service")
        self.assertEqual(result["agent_name"], "service")
        self.assertIn("Synthetic EV inspection", result["agent_response"])
        self.assertIn("INR 420.00", result["agent_response"])

    def test_graph_records_safe_activity_for_supervisor_and_specialist(self) -> None:
        conversation_id = str(uuid.uuid4())
        self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "message": "What is the battery inspection price?",
                "service_query": {"vehicle_category": "electric"},
            }
        )

        with self.session_factory() as session:
            activities = session.scalars(
                select(AgentActivity).where(
                    AgentActivity.conversation_id == conversation_id
                )
            ).all()

        self.assertEqual(
            {activity.agent_name for activity in activities},
            {"supervisor", "service"},
        )
        self.assertTrue(
            all(activity.execution_status == "COMPLETED" for activity in activities)
        )
        self.assertTrue(
            all(activity.sanitized_summary is None for activity in activities)
        )
        self.assertTrue(all(activity.metadata_json == {} for activity in activities))

    def test_supervisor_routes_enquiry_and_persists_to_postgresql(self) -> None:
        result = self.graph.invoke(
            {"enquiry": enquiry_payload(), "message": "Please submit this enquiry."}
        )

        self.assertEqual(result["intent"], "enquiry")
        self.assertEqual(result["agent_name"], "enquiry")
        self.assertEqual(result["execution_status"], "completed")
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Enquiry)), 1)
            self.assertEqual(
                session.scalar(select(func.count()).select_from(ServiceRequest)),
                1,
            )

    def test_supervisor_routes_booking_without_confirming_or_reserving(self) -> None:
        conversation_id = str(uuid.uuid4())
        result = self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "booking_request": booking_payload(self.slot_start),
                "message": "Please request a booking.",
            }
        )

        self.assertEqual(result["intent"], "booking")
        self.assertEqual(result["agent_name"], "booking")
        self.assertEqual(result["execution_status"], "completed")
        self.assertIn("not a confirmed booking", result["agent_response"])
        with self.session_factory() as session:
            proposal = session.scalar(select(BookingProposal))
            self.assertIsNotNone(proposal)
            self.assertEqual(proposal.graph_thread_id, CustomerGraphRuntime.thread_id_for(conversation_id))
            self.assertEqual(session.scalar(select(func.count()).select_from(Booking)), 0)
        snapshot = self.graph._graph.get_state(
            {
                "configurable": {
                    "thread_id": CustomerGraphRuntime.thread_id_for(conversation_id)
                }
            }
        )
        interrupts = [
            pending
            for task in snapshot.tasks
            for pending in task.interrupts
        ]
        self.assertEqual(len(interrupts), 1)
        self.assertEqual(
            set(interrupts[0].value),
            {"proposal_id", "reference", "proposed_slot_starts_at"},
        )
        self.assertNotIn("5555551234", repr(interrupts[0].value))

    def test_public_chat_capability_multiturn_and_duplicate_request_protection(self) -> None:
        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=False,
        )
        with TestClient(app) as client:
            first = client.post(
                "/api/public/chat",
                json={"message": "I have a Tata Nexon EV."},
            )
            self.assertEqual(first.status_code, 200, first.text)
            first_result = first.json()
            self.assertTrue(first_result["requires_more_information"])
            self.assertNotIn("customer_name", first_result)
            self.assertNotIn("contact_number", first_result)
            conversation_id = first_result["conversation_id"]
            token = first_result["conversation_token"]

            unauthorized = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Synthetic EV inspection",
                },
            )
            wrong_token = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Synthetic EV inspection",
                },
                headers={"X-Conversation-Token": "x" * 43},
            )
            self.assertEqual(unauthorized.status_code, 404)
            self.assertEqual(wrong_token.status_code, 404)

            message = {
                "conversation_id": conversation_id,
                "message": "Synthetic EV inspection",
            }
            headers = {"X-Conversation-Token": token}
            second = client.post("/api/public/chat", json=message, headers=headers)
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()["agent_name"], "service")
            self.assertIn("Synthetic EV inspection", second.json()["assistant_response"])
            thread_id = CustomerGraphRuntime.thread_id_for(conversation_id)
            graph_config = {"configurable": {"thread_id": thread_id}}
            turn_count = app.state.customer_graph._graph.get_state(graph_config).values[
                "turn_count"
            ]
            state = app.state.customer_graph.get_public_conversation(
                conversation_id,
                hash_token(token),
            )
            self.assertEqual(state["chat_draft"]["service_code"], "GRAPH-EV")
            self.assertNotIn("contact_number", state["chat_draft"])

            repeated = client.post("/api/public/chat", json=message, headers=headers)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(
                repeated.json()["assistant_response"],
                second.json()["assistant_response"],
            )
            self.assertEqual(
                app.state.customer_graph._graph.get_state(graph_config).values[
                    "turn_count"
                ],
                turn_count,
            )

            booking_intake = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "I want to book this next week.",
                },
                headers=headers,
            )
            self.assertEqual(booking_intake.status_code, 200, booking_intake.text)
            self.assertEqual(booking_intake.json()["status"], "needs_input")
            self.assertIn("exact future date and time", booking_intake.json()["assistant_response"])
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(BookingProposal)), 0)

    def test_public_chat_booking_waits_for_owner_and_returns_resumed_result(self) -> None:
        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=False,
        )
        with TestClient(app) as client:
            requested_start_at = self.slot_start.isoformat()
            submitted = client.post(
                "/api/public/chat",
                json={
                    "message": "Please request a booking.",
                    "context": {
                        "requested_intent": "booking",
                        "customer_name": "Synthetic Graph Customer",
                        "contact_number": "5555551234",
                        "vehicle_category": "electric",
                        "make": "Synthetic",
                        "model": "Test EV",
                        "service_code": "GRAPH-EV",
                        "issue_description": "Synthetic battery inspection request.",
                        "requested_start_at": requested_start_at,
                    },
                },
            )
            self.assertEqual(submitted.status_code, 200, submitted.text)
            pending = submitted.json()
            self.assertTrue(pending["booking_awaiting_owner_approval"])
            self.assertEqual(pending["status"], "awaiting_owner_approval")
            self.assertIsNotNone(pending["proposal_reference"])
            self.assertNotIn("5555551234", submitted.text)
            self.assertNotIn("Synthetic Graph Customer", submitted.text)
            with self.session_factory() as session:
                proposal = session.scalar(select(BookingProposal))
                self.assertIsNotNone(proposal)
                self.assertEqual(session.scalar(select(func.count()).select_from(Booking)), 0)

            self._accept_linked_service_request(proposal)
            self.storage.approve_booking_proposal(proposal.id, self.owner_id)
            worker = BookingDecisionOutboxWorker(
                self.storage,
                lambda: app.state.customer_graph,
            )
            self.assertEqual(worker.dispatch_once(), 1)

            resumed = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": pending["conversation_id"],
                    "message": "Has the owner decided?",
                },
                headers={"X-Conversation-Token": pending["conversation_token"]},
            )
            self.assertEqual(resumed.status_code, 200, resumed.text)
            self.assertEqual(resumed.json()["status"], "completed")
            self.assertIn("booking is confirmed", resumed.json()["assistant_response"])
            self.assertFalse(resumed.json()["booking_awaiting_owner_approval"])
            self.assertEqual(
                client.get("/api/owner/bookings").status_code,
                401,
            )

    def test_public_chat_persists_enquiry_and_complaint_without_duplicate_retries(self) -> None:
        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=False,
        )
        with TestClient(app) as client:
            enquiry_payload = {
                "message": "Please submit an enquiry.",
                "context": {
                    "requested_intent": "enquiry",
                    "customer_name": "Synthetic Graph Customer",
                    "contact_number": "5555551234",
                    "vehicle_category": "electric",
                    "make": "Synthetic",
                    "model": "Test EV",
                    "service_code": "GRAPH-EV",
                    "issue_description": "Synthetic battery inspection request.",
                },
            }
            enquiry = client.post("/api/public/chat", json=enquiry_payload)
            self.assertEqual(enquiry.status_code, 200, enquiry.text)
            self.assertEqual(enquiry.json()["agent_name"], "enquiry")
            self.assertEqual(enquiry.json()["status"], "completed")
            self.assertNotIn("5555551234", enquiry.text)
            self.assertNotIn("Synthetic Graph Customer", enquiry.text)
            enquiry_request = {
                **enquiry_payload,
                "conversation_id": enquiry.json()["conversation_id"],
            }
            enquiry_retry = client.post(
                "/api/public/chat",
                json=enquiry_request,
                headers={
                    "X-Conversation-Token": enquiry.json()["conversation_token"],
                },
            )
            self.assertEqual(enquiry_retry.status_code, 200, enquiry_retry.text)
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Enquiry)), 1)
                self.assertEqual(
                    session.scalar(select(func.count()).select_from(ServiceRequest)),
                    1,
                )

            complaint = client.post(
                "/api/public/chat",
                json={
                    "message": "Please record my complaint.",
                    "context": {
                        "requested_intent": "complaint",
                        "customer_name": "Synthetic Complaint Customer",
                        "contact_number": "5555559876",
                        "vehicle_category": "electric",
                        "make": "Synthetic",
                        "model": "Test EV",
                        "category": "VEHICLE_ISSUE",
                        "description": "Synthetic charging concern for testing.",
                    },
                },
            )
            self.assertEqual(complaint.status_code, 200, complaint.text)
            self.assertEqual(complaint.json()["agent_name"], "complaint")
            self.assertEqual(complaint.json()["status"], "completed")
            self.assertNotIn("5555559876", complaint.text)
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Complaint)), 1)

    def test_customer_followup_reports_verified_enquiry_and_complaint_status(self) -> None:
        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=False,
        )
        with TestClient(app) as client:
            enquiry = client.post(
                "/api/public/chat",
                json={
                    "message": "Please submit this enquiry.",
                    "context": {
                        "requested_intent": "enquiry",
                        **enquiry_payload(),
                    },
                },
            )
            self.assertEqual(enquiry.status_code, 200, enquiry.text)
            enquiry_response = enquiry.json()
            public_state = app.state.customer_graph.get_public_conversation(
                enquiry_response["conversation_id"],
                hash_token(enquiry_response["conversation_token"]),
            )
            self.assertEqual(public_state["intent"], "enquiry", repr(public_state))
            self.assertIsNotNone(public_state["reference"], repr(public_state))
            with self.session_factory() as session:
                service_request = session.scalar(select(ServiceRequest))
                self.assertIsNotNone(service_request)
                service_request_id = service_request.id
            self.storage.set_service_request_decision(
                service_request_id,
                "ACCEPTED",
                self.owner_id,
            )

            enquiry_status = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": enquiry_response["conversation_id"],
                    "message": "Can you check my enquiry status?",
                },
                headers={
                    "X-Conversation-Token": enquiry_response["conversation_token"],
                },
            )
            self.assertEqual(enquiry_status.status_code, 200, enquiry_status.text)
            self.assertEqual(enquiry_status.json()["status"], "completed", enquiry_status.text)
            self.assertIn("enquiry was accepted", enquiry_status.json()["assistant_response"])
            self.assertIn(enquiry_response["assistant_response"].split("Reference: ")[1].split(".")[0], enquiry_status.json()["assistant_response"])

            complaint = client.post(
                "/api/public/chat",
                json={
                    "message": "Please record my complaint.",
                    "context": {
                        "requested_intent": "complaint",
                        **complaint_payload(),
                    },
                },
            )
            self.assertEqual(complaint.status_code, 200, complaint.text)
            complaint_response = complaint.json()
            with self.session_factory() as session:
                complaint_record = session.scalar(select(Complaint))
                self.assertIsNotNone(complaint_record)
                complaint_id = complaint_record.id
            self.storage.set_complaint_status(
                complaint_id,
                "UNDER_REVIEW",
                self.owner_id,
            )

            complaint_status = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": complaint_response["conversation_id"],
                    "message": "What is my complaint status?",
                },
                headers={
                    "X-Conversation-Token": complaint_response["conversation_token"],
                },
            )
            self.assertEqual(complaint_status.status_code, 200, complaint_status.text)
            self.assertEqual(complaint_status.json()["status"], "completed")
            self.assertIn("Complaint status: UNDER_REVIEW", complaint_status.json()["assistant_response"])

    def test_quick_action_complaint_intake_persists_full_details_and_blocks_duplicates(
        self,
    ) -> None:
        from backend.core.security import hash_password

        owner_email = f"owner-complaint-{uuid.uuid4().hex}@example.test"
        owner_password = "Synthetic-owner-password-123!"
        with self.session_factory.begin() as session:
            owner = session.get(OwnerAccount, self.owner_id)
            owner.email = owner_email
            owner.password_hash = hash_password(owner_password)

        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=False,
        )
        with TestClient(app) as client:
            # 1. Generic quick-action message acts only as intent signal.
            turn1 = client.post(
                "/api/public/chat",
                json={"message": "I need to file a complaint."},
            )
            self.assertEqual(turn1.status_code, 200, turn1.text)
            turn1_body = turn1.json()
            self.assertTrue(turn1_body["requires_more_information"])
            self.assertEqual(turn1_body["status"], "needs_input")
            self.assertIn("description of the complaint", turn1_body["assistant_response"])
            conversation_id = turn1_body["conversation_id"]
            headers = {"X-Conversation-Token": turn1_body["conversation_token"]}
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Complaint)), 0)

            # 2. First complaint message + vehicle; missing contact & category.
            turn2 = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "I drive a Tata Nexon EV. The cabin AC stopped cooling after yesterday's service.",
                },
                headers=headers,
            )
            self.assertEqual(turn2.status_code, 200, turn2.text)
            self.assertEqual(turn2.json()["status"], "needs_input")
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Complaint)), 0)

            # 3. Additional complaint details + category; still missing contact.
            turn3 = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Category: SERVICE_QUALITY\nAlso the blower fan rattles loudly.",
                },
                headers=headers,
            )
            self.assertEqual(turn3.status_code, 200, turn3.text)
            self.assertEqual(turn3.json()["status"], "needs_input")

            # 4. Shorter generic message must NOT overwrite previously collected details.
            turn4 = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "I need to file a complaint.",
                },
                headers=headers,
            )
            self.assertEqual(turn4.status_code, 200, turn4.text)
            self.assertEqual(turn4.json()["status"], "needs_input")

            # 5. Contact details complete the submission without losing earlier description.
            turn5 = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Customer name: Synthetic Complaint Driver\nContact number: 5555551234",
                },
                headers=headers,
            )
            self.assertEqual(turn5.status_code, 200, turn5.text)
            turn5_body = turn5.json()
            self.assertEqual(turn5_body["agent_name"], "complaint")
            self.assertEqual(turn5_body["status"], "completed")
            self.assertNotIn("5555551234", turn5.text)

            expected_description = (
                "The cabin AC stopped cooling after yesterday's service. "
                "Also the blower fan rattles loudly."
            )
            with self.session_factory() as session:
                complaints = session.scalars(select(Complaint)).all()
                self.assertEqual(len(complaints), 1)
                self.assertEqual(complaints[0].description, expected_description)
                self.assertNotEqual(complaints[0].description, "I need to file a complaint.")
                self.assertEqual(complaints[0].category, "SERVICE_QUALITY")
                complaint_id = complaints[0].id
                complaint_ref = complaints[0].public_reference

            # 6. Duplicate submission (identical retry AND re-submission in same conversation)
            # must not create a second complaint row.
            retry_turn5 = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Customer name: Synthetic Complaint Driver\nContact number: 5555551234",
                },
                headers=headers,
            )
            self.assertEqual(retry_turn5.status_code, 200, retry_turn5.text)
            repeat_submit = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "Please file my complaint again.",
                },
                headers=headers,
            )
            self.assertEqual(repeat_submit.status_code, 200, repeat_submit.text)
            self.assertIn(complaint_ref, repeat_submit.json()["assistant_response"])
            with self.session_factory() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Complaint)), 1)

            # 7. Owner dashboard displays the validated complaint description and can update status.
            login = client.post(
                "/api/auth/login",
                json={"email": owner_email, "password": owner_password},
            )
            self.assertEqual(login.status_code, 200, login.text)
            owner_complaints = client.get("/api/owner/complaints")
            self.assertEqual(owner_complaints.status_code, 200)
            self.assertEqual(len(owner_complaints.json()), 1)
            self.assertEqual(owner_complaints.json()[0]["description"], expected_description)
            self.assertEqual(owner_complaints.json()[0]["category"], "SERVICE_QUALITY")

            updated = client.patch(
                f"/api/owner/complaints/{complaint_id}/status",
                json={"status": "UNDER_REVIEW"},
                headers={"X-CSRF-Token": login.json()["csrf_token"]},
            )
            self.assertEqual(updated.status_code, 200)

            # 8. Same-conversation status follow-up still works after duplicate protection.
            followup = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": conversation_id,
                    "message": "What is my complaint status?",
                },
                headers=headers,
            )
            self.assertEqual(followup.status_code, 200, followup.text)
            self.assertEqual(followup.json()["status"], "completed")
            self.assertIn("Complaint status: UNDER_REVIEW", followup.json()["assistant_response"])
            self.assertIn(complaint_ref, followup.json()["assistant_response"])

    def _create_paused_booking(self) -> tuple[str, BookingProposal]:
        conversation_id = str(uuid.uuid4())
        self.graph.invoke(
            {
                "conversation_id": conversation_id,
                "booking_request": booking_payload(self.slot_start),
                "message": "Please request a booking.",
            }
        )
        with self.session_factory() as session:
            proposal = session.scalar(select(BookingProposal))
            self.assertIsNotNone(proposal)
            return conversation_id, proposal

    def _accept_linked_service_request(self, proposal: BookingProposal) -> None:
        with self.session_factory() as session:
            service_request_id = session.get(
                BookingProposal, proposal.id
            ).service_request_id
        self.storage.set_service_request_decision(
            service_request_id,
            "ACCEPTED",
            self.owner_id,
        )

    def test_owner_approval_resumes_same_conversation_and_is_idempotent(self) -> None:
        conversation_id, proposal = self._create_paused_booking()
        thread_id = CustomerGraphRuntime.thread_id_for(conversation_id)
        self._accept_linked_service_request(proposal)
        approval = self.storage.approve_booking_proposal(
            proposal.id,
            self.owner_id,
        )
        worker = BookingDecisionOutboxWorker(self.storage, lambda: self.graph)

        self.assertEqual(worker.dispatch_once(), 1)
        self.assertEqual(self.storage.get_outbox_status(approval.outbox_event_id), "DELIVERED")
        with self.session_factory() as session:
            self.assertEqual(
                session.scalar(select(func.count()).select_from(Booking)),
                1,
            )
            self.assertEqual(
                session.scalar(select(func.count()).select_from(BookingProposal)),
                1,
            )
        completed = self.graph._graph.get_state(
            {"configurable": {"thread_id": thread_id}}
        ).values
        self.assertEqual(completed["booking_decision"], "APPROVED")
        self.assertEqual(
            completed["booking_id"],
            str(approval.booking_id),
        )
        self.assertIn("booking is confirmed", completed["agent_response"])
        self.assertEqual(worker.dispatch_once(), 0)

    def test_owner_rejection_resumes_without_creating_booking(self) -> None:
        conversation_id, proposal = self._create_paused_booking()
        self._accept_linked_service_request(proposal)
        event_id = self.storage.reject_booking_proposal(
            proposal.id,
            self.owner_id,
            reason="Synthetic rejection reason.",
        )
        worker = BookingDecisionOutboxWorker(self.storage, lambda: self.graph)

        self.assertEqual(worker.dispatch_once(), 1)
        self.assertEqual(self.storage.get_outbox_status(event_id), "DELIVERED")
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Booking)), 0)
            rejected = session.get(BookingProposal, proposal.id)
            self.assertEqual(rejected.status, "REJECTED")
            self.assertEqual(rejected.decision_reason, "Synthetic rejection reason.")
        state = self.graph._graph.get_state(
            {
                "configurable": {
                    "thread_id": CustomerGraphRuntime.thread_id_for(conversation_id)
                }
            }
        ).values
        self.assertEqual(state["booking_decision"], "REJECTED")
        self.assertIn("No booking was created", state["agent_response"])

    def test_restart_reconciles_resume_completed_before_outbox_completion(self) -> None:
        conversation_id, proposal = self._create_paused_booking()
        self._accept_linked_service_request(proposal)
        approval = self.storage.approve_booking_proposal(proposal.id, self.owner_id)
        restarted_pool, restarted_saver = self._create_checkpointer(self.schema_url)
        try:
            restarted_graph = create_application_graph(
                self.storage,
                checkpointer=restarted_saver,
                tools=self.tools,
            )
            original_complete = self.storage.complete_outbox_event
            completion_attempts = 0

            def fail_first_completion(event_id, worker_id):
                nonlocal completion_attempts
                completion_attempts += 1
                if completion_attempts == 1:
                    raise RuntimeError("Synthetic crash after workflow resume.")
                original_complete(event_id, worker_id)

            worker = BookingDecisionOutboxWorker(
                self.storage,
                lambda: restarted_graph,
            )
            with patch.object(
                self.storage,
                "complete_outbox_event",
                side_effect=fail_first_completion,
            ):
                self.assertEqual(worker.dispatch_once(), 1)
            with self.session_factory.begin() as session:
                event = session.get(OutboxEvent, approval.outbox_event_id)
                event.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)

            restarted_worker = BookingDecisionOutboxWorker(
                self.storage,
                lambda: restarted_graph,
            )
            self.assertEqual(restarted_worker.dispatch_once(), 1)
            self.assertEqual(
                self.storage.get_outbox_status(approval.outbox_event_id),
                "DELIVERED",
            )
            with self.session_factory() as session:
                self.assertEqual(
                    session.scalar(select(func.count()).select_from(Booking)),
                    1,
                )
            state = restarted_graph._graph.get_state(
                {
                    "configurable": {
                        "thread_id": CustomerGraphRuntime.thread_id_for(conversation_id)
                    }
                }
            ).values
            self.assertEqual(state["booking_decision"], "APPROVED")
        finally:
            restarted_pool.close()

    def test_invalid_thread_id_is_retried_without_claiming_success(self) -> None:
        result = self.storage.submit_booking_request(
            booking_payload(self.slot_start),
            priority_category="NORMAL",
            priority_reason="Synthetic test request.",
        )
        proposal_id = result["booking_proposal_id"]
        with self.session_factory() as session:
            proposal = session.get(BookingProposal, proposal_id)
        self._accept_linked_service_request(proposal)
        approval = self.storage.approve_booking_proposal(proposal_id, self.owner_id)
        worker = BookingDecisionOutboxWorker(self.storage, lambda: self.graph)

        self.assertEqual(worker.dispatch_once(), 1)
        self.assertEqual(self.storage.get_outbox_status(approval.outbox_event_id), "PENDING")
        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.last_error_code, "INVALID_WORKFLOW_REFERENCE")
            self.assertEqual(event.attempt_count, 1)

    def test_missing_thread_id_is_retried_without_claiming_success(self) -> None:
        _, proposal = self._create_paused_booking()
        self._accept_linked_service_request(proposal)
        approval = self.storage.approve_booking_proposal(proposal.id, self.owner_id)
        with self.session_factory.begin() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            event.payload = {
                key: value
                for key, value in event.payload.items()
                if key != "thread_id"
            }
        worker = BookingDecisionOutboxWorker(self.storage, lambda: self.graph)

        self.assertEqual(worker.dispatch_once(), 1)
        self.assertEqual(self.storage.get_outbox_status(approval.outbox_event_id), "PENDING")
        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.last_error_code, "INVALID_WORKFLOW_REFERENCE")

    def test_background_outbox_worker_delivers_approved_booking_and_resumes_chat(
        self,
    ) -> None:
        from time import monotonic, sleep
        from backend.core.security import hash_password

        owner_email = f"outbox-owner-{uuid.uuid4().hex}@example.test"
        owner_password = "Synthetic-outbox-password-123!"
        with self.session_factory.begin() as session:
            owner = session.get(OwnerAccount, self.owner_id)
            owner.email = owner_email
            owner.password_hash = hash_password(owner_password)

        app = create_app(
            storage=self.storage,
            checkpointer=self.checkpointer,
            outbox_worker_enabled=True,
        )
        with TestClient(app) as client:
            submitted = client.post(
                "/api/public/chat",
                json={
                    "message": "Please request a booking.",
                    "context": {
                        "requested_intent": "booking",
                        "customer_name": "Synthetic Outbox Customer",
                        "contact_number": "5555551234",
                        "vehicle_category": "electric",
                        "make": "Synthetic",
                        "model": "Test EV",
                        "service_code": "GRAPH-EV",
                        "issue_description": "Synthetic battery inspection request.",
                        "requested_start_at": self.slot_start.isoformat(),
                    },
                },
            )
            self.assertEqual(submitted.status_code, 200, submitted.text)
            pending = submitted.json()
            self.assertTrue(pending["booking_awaiting_owner_approval"])

            login = client.post(
                "/api/auth/login",
                json={"email": owner_email, "password": owner_password},
            )
            self.assertEqual(login.status_code, 200, login.text)
            headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            service_request = client.get("/api/owner/service-requests").json()[0]
            self.assertEqual(
                client.patch(
                    f"/api/owner/service-requests/{service_request['id']}/status",
                    json={"status": "ACCEPTED"},
                    headers=headers,
                ).status_code,
                200,
            )
            proposal = client.get("/api/owner/booking-proposals").json()[0]
            decision = client.post(
                f"/api/owner/booking-proposals/{proposal['id']}/decision",
                json={"decision": "APPROVE"},
                headers=headers,
            )
            self.assertEqual(decision.status_code, 200, decision.text)
            decision_body = decision.json()
            self.assertEqual(decision_body["workflow_resumption"], "DEFERRED")
            event_id = uuid.UUID(decision_body["outbox_event_id"])

            deadline = monotonic() + 5.0
            final_status = None
            while monotonic() < deadline:
                final_status = self.storage.get_outbox_status(event_id)
                if final_status == "DELIVERED":
                    break
                sleep(0.1)
            self.assertEqual(final_status, "DELIVERED")

            with self.session_factory() as session:
                event = session.get(OutboxEvent, event_id)
                self.assertIsNotNone(event)
                self.assertEqual(event.status, "DELIVERED")
                self.assertIsNotNone(event.delivered_at)
                self.assertIsNone(event.lease_owner)
                self.assertGreaterEqual(event.attempt_count, 1)

            resumed = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": pending["conversation_id"],
                    "message": "Please check the status of my booking proposal.",
                },
                headers={"X-Conversation-Token": pending["conversation_token"]},
            )
            self.assertEqual(resumed.status_code, 200, resumed.text)
            self.assertEqual(resumed.json()["status"], "completed")
            self.assertIn("booking is confirmed", resumed.json()["assistant_response"])

    def test_outbox_worker_retries_transient_failure_recovers_and_dead_letters_at_limit(
        self,
    ) -> None:
        from persistence.postgres_storage import MAX_OUTBOX_ATTEMPTS

        conversation_id, proposal = self._create_paused_booking()
        self._accept_linked_service_request(proposal)
        approval = self.storage.approve_booking_proposal(proposal.id, self.owner_id)
        worker = BookingDecisionOutboxWorker(self.storage, lambda: self.graph)

        with patch.object(
            self.graph,
            "resume_booking_decision",
            side_effect=RuntimeError("Synthetic transient resume failure"),
        ):
            self.assertEqual(worker.dispatch_once(), 1)

        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.status, "PENDING")
            self.assertEqual(event.attempt_count, 1)
            self.assertEqual(event.last_error_code, "WORKFLOW_RESUME_FAILED")
            self.assertGreater(event.available_at, datetime.now(timezone.utc) - timedelta(seconds=1))
            self.assertEqual(session.get(Booking, approval.booking_id).status, "CONFIRMED")

        # While deferred with future available_at, worker must not reclaim prematurely.
        self.assertEqual(worker.dispatch_once(), 0)

        # Once retry backoff elapses, worker recovers and delivers the event.
        with self.session_factory.begin() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            event.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertEqual(worker.dispatch_once(), 1)
        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.status, "DELIVERED")
            self.assertEqual(event.attempt_count, 2)
            self.assertIsNotNone(event.delivered_at)

        # Exhausted retry limit transitions event to DEAD.
        with self.session_factory.begin() as session:
            service = session.scalar(select(Service).where(Service.service_code == "GRAPH-EV"))
            slot2 = AppointmentSlot(
                slot_code="GRAPH-EV-SLOT-2",
                service_id=service.id,
                vehicle_category="electric",
                starts_at=self.slot_start + timedelta(days=1),
                ends_at=self.slot_start + timedelta(days=1, hours=1),
                is_enabled=True,
                configuration_source="SAMPLE",
                is_sample=True,
            )
            session.add(slot2)
        conversation_id2 = str(uuid.uuid4())
        self.graph.invoke(
            {
                "conversation_id": conversation_id2,
                "booking_request": booking_payload(self.slot_start + timedelta(days=1)),
                "message": "Please request a booking.",
            }
        )
        with self.session_factory() as session:
            proposal2 = session.scalar(
                select(BookingProposal).where(
                    BookingProposal.graph_thread_id
                    == CustomerGraphRuntime.thread_id_for(conversation_id2)
                )
            )
            self.assertIsNotNone(proposal2)
        self._accept_linked_service_request(proposal2)
        approval2 = self.storage.approve_booking_proposal(proposal2.id, self.owner_id)
        with self.session_factory.begin() as session:
            event2 = session.get(OutboxEvent, approval2.outbox_event_id)
            event2.attempt_count = MAX_OUTBOX_ATTEMPTS - 1
            event2.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        with patch.object(
            self.graph,
            "resume_booking_decision",
            side_effect=RuntimeError("Synthetic persistent failure"),
        ):
            self.assertEqual(worker.dispatch_once(), 1)
        with self.session_factory() as session:
            event2 = session.get(OutboxEvent, approval2.outbox_event_id)
            self.assertEqual(event2.status, "DEAD")
            self.assertEqual(event2.attempt_count, MAX_OUTBOX_ATTEMPTS)
            self.assertEqual(event2.last_error_code, "WORKFLOW_RESUME_FAILED")
        self.assertEqual(worker.dispatch_once(), 0)

    def test_supervisor_routes_complaint_and_persists_for_owner_review(self) -> None:
        result = self.graph.invoke(
            {
                "complaint": complaint_payload(),
                "message": "I want to file a complaint.",
            }
        )

        self.assertEqual(result["intent"], "complaint")
        self.assertEqual(result["agent_name"], "complaint")
        self.assertEqual(result["execution_status"], "completed")
        with self.session_factory() as session:
            complaint = session.scalar(select(Complaint))
            self.assertIsNotNone(complaint)
            self.assertEqual(complaint.status, "OPEN")

    def test_missing_or_invalid_customer_information_is_not_persisted(self) -> None:
        missing = self.graph.invoke({"requested_intent": "enquiry"})
        invalid_payload = enquiry_payload()
        invalid_payload["contact_number"] = "not-a-phone"
        invalid = self.graph.invoke(
            {
                "requested_intent": "enquiry",
                "enquiry": invalid_payload,
            }
        )

        self.assertEqual(missing["execution_status"], "needs_input")
        self.assertIn("contact number", missing["agent_response"])
        self.assertEqual(invalid["execution_status"], "needs_input")
        self.assertNotIn("not-a-phone", invalid["agent_response"])
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Enquiry)), 0)

    def test_postgres_tools_are_injected_and_legacy_storage_is_rejected(self) -> None:
        result = self.graph.invoke(
            {
                "requested_intent": "service",
                "service_query": {"service_code": "GRAPH-EV"},
                "message": "Check this configured service.",
            }
        )
        self.assertEqual(result["agent_name"], "service")
        self.assertIs(self.tools.storage, self.storage)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            slots = root / "slots.json"
            slots.write_text('{"slots": []}', encoding="utf-8")
            legacy_storage = SQLiteStorage(root / "legacy.sqlite3", slots)
            with self.assertRaises(TypeError):
                create_application_graph(
                    legacy_storage,  # type: ignore[arg-type]
                    checkpointer=self.checkpointer,
                )
            with self.assertRaises(TypeError):
                create_application_graph(
                    self.storage,
                    checkpointer=InMemorySaver(),  # type: ignore[arg-type]
                )

    @patch.dict(os.environ, {"GROQ_API_KEY": "test-key-not-used"})
    @patch("backend.customer_graph.ChatGroq")
    def test_invalid_routing_decision_stops_before_specialist(self, chat_groq):
        runnable = Mock()
        runnable.with_structured_output.return_value = runnable
        runnable.invoke.return_value = {"intent": "unconfigured-agent"}
        chat_groq.return_value = runnable

        result = self.graph.invoke({"message": "I need help with my vehicle."})

        self.assertEqual(result["agent_name"], "supervisor")
        self.assertEqual(result["execution_status"], "needs_input")
        self.assertIsNone(result["intent"])

    @patch.dict(os.environ, {"GROQ_API_KEY": "test-key-not-used"})
    @patch("backend.customer_graph.ChatGroq")
    def test_ambiguous_classification_redacts_contact_details(self, chat_groq):
        runnable = Mock()
        runnable.with_structured_output.return_value = runnable
        runnable.invoke.return_value = {"intent": "faq"}
        chat_groq.return_value = runnable

        self.graph.invoke(
            {
                "message": (
                    "Please help with my vehicle. Phone 9876543210 "
                    "or email driver@example.test."
                )
            }
        )

        prompt = runnable.invoke.call_args.args[0]
        self.assertNotIn("9876543210", prompt)
        self.assertNotIn("driver@example.test", prompt)
        self.assertIn("[REDACTED PHONE]", prompt)
        self.assertIn("[REDACTED EMAIL]", prompt)
        self.assertIn("JSON", prompt)

    @patch.dict(os.environ, {"GROQ_API_KEY": "test-key-not-used"})
    @patch("backend.customer_graph._classify_ambiguous_request")
    def test_provider_failure_returns_safe_supervisor_result(self, classify):
        classify.side_effect = APIError(
            "Synthetic provider failure",
            request=Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
            body=None,
        )

        result = self.graph.invoke(
            {"message": "I need help with an unusual vehicle issue."}
        )

        self.assertEqual(result["agent_name"], "supervisor")
        self.assertEqual(result["execution_status"], "failed")
        self.assertIn("temporarily unavailable", result["agent_response"])
        self.assertNotIn("Synthetic provider failure", result["agent_response"])

    def test_customer_graph_and_tools_are_cached_per_application(self) -> None:
        app_state = SimpleNamespace(
            storage=self.storage,
            agent_tools=self.tools,
            customer_graph=None,
            checkpointer=self.checkpointer,
        )
        request = SimpleNamespace(app=SimpleNamespace(state=app_state))

        first = get_customer_graph(request)
        second = get_customer_graph(request)

        self.assertIs(first, second)

    def test_application_lifespan_initializes_and_closes_checkpoint_resources(
        self,
    ) -> None:
        lifecycle_engine = create_engine(
            self.lifecycle_url,
            pool_pre_ping=True,
            hide_parameters=True,
        )
        Base.metadata.create_all(lifecycle_engine)
        lifecycle_engine.dispose()
        with patch.dict(os.environ, {"DATABASE_URL": self.lifecycle_url}):
            app = create_app()
            with TestClient(app):
                checkpointer = app.state.checkpointer
                pool = app.state.checkpointer_pool
                worker_task = app.state.outbox_worker_task
                self.assertIsNotNone(checkpointer)
                self.assertIsNotNone(pool)
                self.assertIsNotNone(app.state.outbox_worker)
                self.assertIsNotNone(worker_task)
                lifecycle_engine = create_engine(
                    self.lifecycle_url,
                    pool_pre_ping=True,
                    hide_parameters=True,
                )
                try:
                    self.assertIn(
                        "checkpoints",
                        inspect(lifecycle_engine).get_table_names(),
                    )
                finally:
                    lifecycle_engine.dispose()

        self.assertIsNone(app.state.checkpointer)
        self.assertIsNone(app.state.checkpointer_pool)
        self.assertIsNone(app.state.outbox_worker_task)
        self.assertTrue(worker_task.done())
        self.assertTrue(pool.closed)
