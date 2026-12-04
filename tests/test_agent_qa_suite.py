from __future__ import annotations

import os
import re
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from backend.checkpointing import create_checkpoint_resources
from backend.customer_chat import prepare_customer_turn
from backend.customer_graph import create_application_graph
from persistence.models import AppointmentSlot, Base, Enquiry, Service
from persistence.postgres_storage import PostgresStorage
from specialists.postgres_tools import PostgresAgentTools


class AgentQASuiteTests(unittest.TestCase):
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
                "Agent QA suite requires an isolated database named "
                "voltcare_stage1_test_<suffix>."
            )

        cls.admin_engine = create_engine(test_url, pool_pre_ping=True, hide_parameters=True)
        cls.schema = "vc_qa_suite_" + uuid.uuid4().hex
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{cls.schema}"'))

        cls.schema_url = make_url(test_url).update_query_dict(
            {"options": f"-csearch_path={cls.schema}"}
        ).render_as_string(hide_password=False)
        cls.engine = create_engine(cls.schema_url, pool_pre_ping=True, hide_parameters=True)
        Base.metadata.create_all(cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls.storage = PostgresStorage(cls.session_factory)
        cls.tools = PostgresAgentTools(cls.storage)
        cls.checkpoint_pool, cls.checkpointer = create_checkpoint_resources(cls.schema_url)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "checkpoint_pool", None) is not None:
            cls.checkpoint_pool.close()
        if getattr(cls, "engine", None) is not None:
            Base.metadata.drop_all(cls.engine)
            cls.engine.dispose()
        if getattr(cls, "admin_engine", None) is not None:
            with cls.admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA "{cls.schema}" CASCADE'))
            cls.admin_engine.dispose()

    def setUp(self) -> None:
        with self.session_factory.begin() as session:
            for table in reversed(Base.metadata.sorted_tables):
                session.execute(delete(table))
            session.add_all(
                [
                    Service(
                        service_code="CONV-BRAKE",
                        name="Brake inspection",
                        vehicle_category="conventional",
                        description="Inspect brake pads and discs.",
                        estimated_price_minor=50000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                    Service(
                        service_code="CONV-GEN",
                        name="General servicing",
                        vehicle_category="conventional",
                        description="Routine conventional servicing.",
                        estimated_price_minor=150000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                    Service(
                        service_code="CONV-TYRE",
                        name="Tyre check",
                        vehicle_category="conventional",
                        description="Tyre tread and pressure check.",
                        estimated_price_minor=30000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                    Service(
                        service_code="EV-BATTERY",
                        name="Battery check",
                        vehicle_category="electric",
                        description="EV high-voltage battery health check.",
                        estimated_price_minor=80000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                    Service(
                        service_code="EV-GEN",
                        name="General servicing",
                        vehicle_category="electric",
                        description="Routine EV general servicing.",
                        estimated_price_minor=150000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                    Service(
                        service_code="EV-TYRE",
                        name="Tyre check",
                        vehicle_category="electric",
                        description="EV tyre tread and pressure check.",
                        estimated_price_minor=30000,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=True,
                    ),
                ]
            )
            now = datetime.now(timezone.utc)
            session.add(
                AppointmentSlot(
                    slot_code="QA-SLOT-1",
                    vehicle_category="electric",
                    starts_at=now + timedelta(days=3),
                    ends_at=now + timedelta(days=3, hours=1),
                    is_enabled=True,
                    configuration_source="SAMPLE",
                    is_sample=True,
                )
            )
        self.graph = create_application_graph(
            self.storage,
            checkpointer=self.checkpointer,
            tools=self.tools,
        )

    def test_forty_plus_customer_questions_route_and_respond_appropriately(self) -> None:
        cases: list[tuple[str, set[str]]] = [
            # FAQ (7)
            ("What are your working hours?", {"faq"}),
            ("Where is your service centre?", {"faq"}),
            ("How can I contact you?", {"faq"}),
            ("What is your cancellation policy?", {"faq"}),
            ("What is your warranty policy?", {"faq"}),
            ("How does VoltCare AI handle booking confirmations?", {"faq"}),
            ("What types of vehicles do you support?", {"faq", "service"}),
            # Service / EV / Conventional / Prices (13)
            ("What services do you offer?", {"service"}),
            ("What services are available for my vehicle?", {"service"}),
            ("What are your EV maintenance services?", {"service"}),
            ("What services do you provide for EVs?", {"service"}),
            ("Do you service electric vehicles?", {"service"}),
            ("Do you repair conventional vehicles?", {"service"}),
            ("What maintenance services do you offer?", {"service"}),
            ("How much does a service cost?", {"service"}),
            ("How much does EV-BATTERY cost?", {"service"}),
            ("How much does CONV-BRAKE cost?", {"service"}),
            ("How much does an oil change cost?", {"service"}),
            ("What is included in battery maintenance?", {"service"}),
            ("Explain your services before I book.", {"service"}),
            # Vehicle problems & Enquiries (8)
            ("My EV is not charging.", {"enquiry"}),
            ("My battery of vehicle is not charging fastly.", {"enquiry"}),
            ("My car is making a strange noise.", {"enquiry"}),
            ("My vehicle needs inspection.", {"enquiry"}),
            ("I need help repairing my vehicle.", {"enquiry"}),
            ("I want to make an enquiry.", {"enquiry"}),
            ("I have an enquiry about vehicle service.", {"enquiry"}),
            ("I want to enquire about a repair.", {"enquiry"}),
            # Booking & Appointment changes (6)
            ("I want to book a service.", {"booking"}),
            ("I want to book an appointment.", {"booking"}),
            ("Can I book tomorrow?", {"booking"}),
            ("What appointment slots are available?", {"booking"}),
            ("I want to reschedule my appointment.", {"booking"}),
            ("I want to cancel my booking.", {"booking"}),
            # Complaints (6)
            ("I have a complaint.", {"complaint"}),
            ("I need to file a complaint.", {"complaint"}),
            ("I am unhappy with your service.", {"complaint"}),
            ("My vehicle was not repaired properly.", {"complaint"}),
            ("I want to report poor service.", {"complaint"}),
            ("I want to know how to raise a complaint.", {"complaint"}),
            # Multi-intent / Ambiguous (2)
            ("I need information about your services.", {"service", "faq"}),
            ("Can you explain your services before I book?", {"service"}),
        ]
        self.assertGreaterEqual(len(cases), 40)

        for question, allowed_intents in cases:
            cid = uuid.uuid4()
            turn = prepare_customer_turn(
                conversation_id=cid,
                message=question,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            result = self.graph.invoke(
                turn.request,
                intake_response=turn.intake_response,
            )
            resolved_intent = turn.request.get("requested_intent") or result.get("intent")
            self.assertIn(
                resolved_intent,
                allowed_intents,
                f"Question {question!r} routed to {resolved_intent!r}, expected one of {allowed_intents}",
            )
            self.assertTrue(result.get("agent_response"))
            self.assertNotIn("appointment is confirmed", str(result.get("agent_response")).lower())

    def test_multiturn_ev_charging_enquiry_preserves_issue_and_vehicle(self) -> None:
        cid = uuid.uuid4()
        t1 = prepare_customer_turn(
            conversation_id=cid,
            message="My EV is not charging.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )
        self.assertEqual(t1.request.get("requested_intent"), "enquiry")
        self.assertEqual(t1.chat_draft.get("issue_description"), "My EV is not charging.")
        self.assertIsNotNone(t1.intake_response)

        t2 = prepare_customer_turn(
            conversation_id=cid,
            message="It is a Tata Nexon EV.",
            context=None,
            previous_draft=t1.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(t2.request.get("requested_intent"), "enquiry")
        self.assertEqual(t2.chat_draft.get("make"), "Tata")
        self.assertEqual(t2.chat_draft.get("model"), "Nexon")
        self.assertEqual(t2.chat_draft.get("vehicle_category"), "electric")
        self.assertEqual(t2.chat_draft.get("issue_description"), "My EV is not charging.")

        t3 = prepare_customer_turn(
            conversation_id=cid,
            message="The charging stops after a few minutes.",
            context=None,
            previous_draft=t2.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(t3.request.get("requested_intent"), "enquiry")
        self.assertEqual(
            t3.chat_draft.get("issue_description"),
            "My EV is not charging. The charging stops after a few minutes.",
        )

        t4 = prepare_customer_turn(
            conversation_id=cid,
            message="I want someone to inspect it. Service: EV-BATTERY\nCustomer name: Aarav Mehta\nContact number: 9876543210",
            context=None,
            previous_draft=t3.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertIsNone(t4.intake_response)
        self.assertIsNotNone(t4.request.get("enquiry"))
        res = self.graph.invoke(t4.request, chat_draft=t4.chat_draft)
        self.assertEqual(res.get("execution_status"), "completed")
        self.assertEqual(res.get("agent_name"), "enquiry")
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Enquiry)), 1)
