from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.core.config import Settings
from backend.customer_chat import (
    CustomerChatContext,
    PublicChatRequest,
    prepare_customer_turn,
)
from backend.dependencies import get_agent_tools, get_customer_graph
from backend.main import create_app
from backend.schemas import BookingRequestCreate


class FakeGraph:
    def __init__(self) -> None:
        self.states: dict[str, dict] = {}
        self.invoke_count = 0
        self.last_request: dict | None = None

    def invoke(
        self,
        request: dict,
        *,
        conversation_capability_hash: str,
        customer_turn_fingerprint: str,
        chat_draft: dict[str, str],
        intake_response: str | None,
        status_response: str | None = None,
    ) -> dict:
        self.invoke_count += 1
        self.last_request = request
        conversation_id = request["conversation_id"]
        intent = request.get("requested_intent")
        self.states[conversation_id] = {
            "conversation_capability_hash": conversation_capability_hash,
            "customer_turn_fingerprint": customer_turn_fingerprint,
            "chat_draft": dict(chat_draft),
            "agent_name": "supervisor" if intake_response or status_response else intent,
            "intent": intent,
            "execution_status": "needs_input" if intake_response else "completed",
            "agent_response": (
                status_response
                or intake_response
                or "Synthetic public assistant response."
            ),
            "reference": None,
            "booking_pending": False,
            "booking_proposal_exists": False,
        }
        return self.states[conversation_id]

    def get_public_conversation(
        self,
        conversation_id,
        supplied_capability_hash: str,
        supplied_turn_fingerprint: str | None = None,
    ) -> dict:
        import hmac

        state = self.states.get(str(conversation_id))
        if state is None or not hmac.compare_digest(
            state["conversation_capability_hash"],
            supplied_capability_hash,
        ):
            raise ValueError("The conversation is unavailable.")
        return {
            **state,
            "duplicate_customer_turn": bool(
                supplied_turn_fingerprint
                and hmac.compare_digest(
                    state["customer_turn_fingerprint"],
                    supplied_turn_fingerprint,
                )
            ),
        }


class FakeTools:
    storage = None

    def list_configured_services(self):
        return [
            SimpleNamespace(
                service_code="EV-BATTERY",
                name="Synthetic battery health check",
                vehicle_category="electric",
            )
        ]


class ConfiguredBookingTools(FakeTools):
    def list_configured_services(self):
        return [
            SimpleNamespace(
                service_code="EV-BATTERY",
                name="Battery check",
                vehicle_category="electric",
            )
        ]


class CustomerChatIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tools = FakeTools()
        self.conversation_id = uuid4()

    def test_missing_issue_description_is_never_invented_or_routed_to_storage(self) -> None:
        result = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I want a Synthetic battery health check.",
            context=CustomerChatContext(
                requested_intent="booking",
                customer_name="Synthetic Customer",
                contact_number="5555551234",
                vehicle_category="electric",
                make="Tata",
                model="Nexon",
                service_code="EV-BATTERY",
                requested_start_at=(
                    datetime.now(timezone.utc) + timedelta(days=2)
                ),
            ),
            previous_draft={},
            tools=self.tools,
        )

        self.assertIsNone(result.request.get("booking_request"))
        self.assertIn("short description", result.intake_response)
        self.assertNotIn("issue_description", result.chat_draft)

    def test_collects_vehicle_and_service_across_turns_without_contact_data(self) -> None:
        first = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I have a Tata Nexon EV.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )
        self.assertEqual(first.chat_draft["make"], "Tata")
        self.assertEqual(first.chat_draft["model"], "Nexon")
        self.assertEqual(first.chat_draft["vehicle_category"], "electric")
        self.assertNotIn("customer_name", first.chat_draft)
        self.assertNotIn("contact_number", first.chat_draft)

        second = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I want a Synthetic battery health check.",
            context=None,
            previous_draft=first.chat_draft,
            tools=self.tools,
        )
        self.assertEqual(second.request["requested_intent"], "service")
        self.assertEqual(
            second.request["service_query"],
            {"service_code": "EV-BATTERY", "vehicle_category": "electric"},
        )
        self.assertEqual(second.chat_draft["service_code"], "EV-BATTERY")

    def test_incomplete_workflow_keeps_its_route_when_follow_up_mentions_service(self) -> None:
        first = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I need an enquiry for my vehicle service.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )
        second = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I drive a Tata Nexon EV and want service EV-BATTERY.",
            context=None,
            previous_draft=first.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )

        self.assertEqual(second.request["requested_intent"], "enquiry")
        self.assertIn("your name", second.intake_response)
        self.assertEqual(second.chat_draft["service_code"], "EV-BATTERY")

    def test_completed_workflow_does_not_capture_later_service_questions(self) -> None:
        result = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="How much does EV-BATTERY cost?",
            context=None,
            previous_draft={"workflow": "enquiry"},
            tools=self.tools,
            previous_execution_status="completed",
        )

        self.assertEqual(result.request["requested_intent"], "service")
        self.assertIsNone(result.intake_response)

    def test_booking_requests_exact_time_and_current_contact_before_routing(self) -> None:
        previous = {
            "vehicle_category": "electric",
            "make": "Tata",
            "model": "Nexon",
            "service_code": "EV-BATTERY",
            "issue_description": "Customer requests EV-BATTERY service.",
        }
        incomplete = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I want to book it next week.",
            context=None,
            previous_draft=previous,
            tools=self.tools,
        )
        self.assertIsNone(incomplete.request.get("booking_request"))
        self.assertIn("exact future date and time", incomplete.intake_response)
        self.assertIn("10-digit contact number", incomplete.intake_response)

        start_at = datetime.now(timezone.utc) + timedelta(days=4)
        complete = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="Please book this service.",
            context=CustomerChatContext(
                requested_intent="booking",
                customer_name="Synthetic Customer",
                contact_number="5555551234",
                requested_start_at=start_at,
            ),
            previous_draft=previous,
            tools=self.tools,
        )
        self.assertIsNone(complete.intake_response)
        self.assertEqual(complete.request["booking_request"]["service_code"], "EV-BATTERY")
        self.assertEqual(
            complete.request["booking_request"]["contact_number"],
            "5555551234",
        )
        self.assertNotIn("contact_number", complete.chat_draft)

    def test_complete_labeled_booking_request_is_parsed_and_sent_to_graph(self) -> None:
        tools = ConfiguredBookingTools()
        graph = FakeGraph()
        settings = Settings(
            environment="test",
            cors_allowed_origins=("http://localhost:5173",),
            owner_session_ttl_hours=1,
            owner_cookie_secure=False,
            owner_session_cookie_name="test-session",
            owner_csrf_cookie_name="test-csrf",
        )
        app = create_app(storage=object(), settings=settings, outbox_worker_enabled=False)
        app.dependency_overrides[get_customer_graph] = lambda: graph
        app.dependency_overrides[get_agent_tools] = lambda: tools
        requested_day = datetime.now(timezone.utc) + timedelta(days=7)
        requested_date = requested_day.date().isoformat()
        labeled_date = requested_day.strftime("%d %B %Y")
        message = "\n".join(
            (
                "Booking request",
                "Vehicle make: Tata",
                "Vehicle model: Nexon EV",
                "Vehicle type: Electric",
                "Service: Battery Health Check",
                "Service description: My EV battery drains quickly. "
                "I want its health and performance inspected.",
                f"Preferred date: {labeled_date}",
                "Preferred time: 10:30 AM",
                "Timezone: Asia/Kolkata (UTC+05:30)",
                "Customer name: Synthetic Customer",
                "Contact number: 5555550123",
            )
        )

        with TestClient(app) as client:
            response = client.post("/api/public/chat", json={"message": message})

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["requires_more_information"])
        self.assertEqual(body["agent_name"], "booking")
        self.assertEqual(body["status"], "completed")
        self.assertIsNotNone(graph.last_request)
        booking = BookingRequestCreate.model_validate(
            graph.last_request["booking_request"]
        )
        self.assertEqual(booking.vehicle_category, "electric")
        self.assertEqual(booking.make, "Tata")
        self.assertEqual(booking.model, "Nexon EV")
        self.assertEqual(booking.service_code, "EV-BATTERY")
        self.assertEqual(
            booking.issue_description,
            "My EV battery drains quickly. I want its health and performance inspected.",
        )
        self.assertEqual(booking.requested_start_at.date().isoformat(), requested_date)
        self.assertEqual(booking.requested_start_at.hour, 10)
        self.assertEqual(booking.requested_start_at.minute, 30)
        self.assertEqual(
            booking.requested_start_at.utcoffset(),
            timedelta(hours=5, minutes=30),
        )
        self.assertEqual(booking.customer_name, "Synthetic Customer")
        self.assertEqual(booking.contact_number, "5555550123")
        self.assertNotIn("customer_name", graph.last_request)
        self.assertNotIn("contact_number", graph.last_request)

    def test_labeled_past_booking_date_is_rejected(self) -> None:
        past_date = (
            datetime.now(timezone.utc) - timedelta(days=1)
        ).strftime("%d %B %Y")
        message = "\n".join(
            (
                "Booking request",
                "Vehicle make: Tata",
                "Vehicle model: Nexon EV",
                "Vehicle type: Electric",
                "Service: Battery check",
                "Service description: Please inspect my vehicle battery.",
                f"Preferred date: {past_date}",
                "Preferred time: 10:30 AM",
                "Timezone: Asia/Kolkata (UTC+05:30)",
                "Customer name: Synthetic Customer",
                "Contact number: 5555550123",
            )
        )
        result = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message=message,
            context=None,
            previous_draft={},
            tools=ConfiguredBookingTools(),
        )

        self.assertIsNone(result.request.get("booking_request"))
        self.assertIn("future appointment date and time", result.intake_response)

    def test_booking_still_requires_timezone_and_active_service_match(self) -> None:
        message = "\n".join(
            (
                "Booking request",
                "Vehicle make: Tata",
                "Vehicle model: Nexon EV",
                "Vehicle type: Electric",
                "Service: Unconfigured battery replacement",
                "Service description: Please inspect my vehicle battery.",
                "Preferred date: 2030-12-10",
                "Preferred time: 10:30 AM",
                "Customer name: Synthetic Customer",
                "Contact number: 5555550123",
            )
        )
        result = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message=message,
            context=None,
            previous_draft={},
            tools=self.tools,
        )

        self.assertIsNone(result.request.get("booking_request"))
        self.assertIn("active configured service", result.intake_response)

    def test_invalid_conversation_id_and_contact_context_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PublicChatRequest.model_validate(
                {"conversation_id": "00000000-0000-0000-0000-000000000001", "message": "Hi"}
            )
        with self.assertRaises(ValidationError):
            CustomerChatContext.model_validate({"contact_number": "not-a-phone"})

    def test_public_chat_requires_capability_and_deduplicates_retries(self) -> None:
        graph = FakeGraph()
        settings = Settings(
            environment="test",
            cors_allowed_origins=("http://localhost:5173",),
            owner_session_ttl_hours=1,
            owner_cookie_secure=False,
            owner_session_cookie_name="test-session",
            owner_csrf_cookie_name="test-csrf",
        )
        app = create_app(storage=object(), settings=settings, outbox_worker_enabled=False)
        app.dependency_overrides[get_customer_graph] = lambda: graph
        app.dependency_overrides[get_agent_tools] = lambda: self.tools

        with TestClient(app) as client:
            started = client.post(
                "/api/public/chat",
                json={"message": "I have a Tata Nexon EV."},
            )
            self.assertEqual(started.status_code, 200, started.text)
            body = started.json()
            self.assertTrue(body["conversation_token"])
            self.assertTrue(body["requires_more_information"])
            conversation_id = body["conversation_id"]

            no_capability = client.post(
                "/api/public/chat",
                json={"conversation_id": conversation_id, "message": "Hi again"},
            )
            wrong_capability = client.post(
                "/api/public/chat",
                json={"conversation_id": conversation_id, "message": "Hi again"},
                headers={"X-Conversation-Token": "A" * 43},
            )
            self.assertEqual(no_capability.status_code, 404)
            self.assertEqual(wrong_capability.status_code, 404)
            other_conversation = client.post(
                "/api/public/chat",
                json={"message": "I drive a Hyundai Ioniq EV."},
            )
            self.assertEqual(other_conversation.status_code, 200)
            cross_conversation = client.post(
                "/api/public/chat",
                json={
                    "conversation_id": other_conversation.json()["conversation_id"],
                    "message": "Continue my conversation.",
                },
                headers={"X-Conversation-Token": body["conversation_token"]},
            )
            self.assertEqual(cross_conversation.status_code, 404)

            continuation = {
                "conversation_id": conversation_id,
                "message": "Synthetic battery health check",
            }
            headers = {"X-Conversation-Token": body["conversation_token"]}
            first = client.post("/api/public/chat", json=continuation, headers=headers)
            invocation_count = graph.invoke_count
            retry = client.post("/api/public/chat", json=continuation, headers=headers)
            self.assertEqual(first.status_code, 200)
            self.assertEqual(retry.status_code, 200)
            self.assertEqual(graph.invoke_count, invocation_count)
            self.assertEqual(first.json()["assistant_response"], retry.json()["assistant_response"])
            self.assertEqual(
                client.get("/api/owner/dashboard").status_code,
                401,
            )

    def test_public_chat_validates_input_and_rate_limits(self) -> None:
        graph = FakeGraph()
        settings = Settings(
            environment="test",
            cors_allowed_origins=("http://localhost:5173",),
            owner_session_ttl_hours=1,
            owner_cookie_secure=False,
            owner_session_cookie_name="test-session",
            owner_csrf_cookie_name="test-csrf",
        )
        app = create_app(storage=object(), settings=settings, outbox_worker_enabled=False)
        app.dependency_overrides[get_customer_graph] = lambda: graph
        app.dependency_overrides[get_agent_tools] = lambda: self.tools

        with TestClient(app) as client:
            invalid = client.post(
                "/api/public/chat",
                json={"message": "Please book.", "context": {"contact_number": "bad"}},
            )
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn("bad", invalid.text)

            request_body = {
                "conversation_id": str(uuid4()),
                "message": "Please continue.",
            }
            responses = [
                client.post("/api/public/chat", json=request_body)
                for _ in range(31)
            ]
            self.assertEqual([item.status_code for item in responses[:29]], [404] * 29)
            self.assertEqual(responses[29].status_code, 429)

    def test_generic_complaint_suggestion_is_not_saved_as_description(self) -> None:
        first = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I need to file a complaint.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )

        self.assertEqual(first.request["requested_intent"], "complaint")
        self.assertIsNone(first.request.get("complaint"))
        self.assertNotIn("description", first.chat_draft)
        self.assertIn("description of the complaint", first.intake_response)

        second = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message=(
                "Customer name: Synthetic Customer\n"
                "Contact number: 5555551234\n"
                "Vehicle type: Electric\n"
                "Vehicle make: Tata\n"
                "Vehicle model: Nexon EV\n"
                "Complaint category: SERVICE_QUALITY\n"
                "Complaint description: The cabin AC stopped cooling immediately after yesterday's service."
            ),
            context=None,
            previous_draft=first.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )

        self.assertIsNone(second.intake_response)
        self.assertIsNotNone(second.request.get("complaint"))
        self.assertEqual(
            second.request["complaint"]["description"],
            "The cabin AC stopped cooling immediately after yesterday's service.",
        )
        self.assertEqual(second.request["complaint"]["category"], "SERVICE_QUALITY")

    def test_complaint_details_across_multiple_messages_and_no_overwrite_by_generic(self) -> None:
        turn1 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I need to file a complaint.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )
        self.assertNotIn("description", turn1.chat_draft)

        turn2 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="The brakes started squeaking loudly right after yesterday's inspection.",
            context=None,
            previous_draft=turn1.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(
            turn2.chat_draft["description"],
            "The brakes started squeaking loudly right after yesterday's inspection.",
        )
        self.assertEqual(turn2.chat_draft["category"], "VEHICLE_ISSUE")

        turn3 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I drive a Tata Nexon EV. Also the steering pulls left when braking.",
            context=None,
            previous_draft=turn2.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(turn3.chat_draft["make"], "Tata")
        self.assertEqual(turn3.chat_draft["model"], "Nexon")
        self.assertEqual(turn3.chat_draft["vehicle_category"], "electric")
        self.assertEqual(
            turn3.chat_draft["description"],
            "The brakes started squeaking loudly right after yesterday's inspection. "
            "Also the steering pulls left when braking.",
        )

        # A shorter generic message must never overwrite or clear the collected description or vehicle.
        turn4 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I need to file a complaint.",
            context=None,
            previous_draft=turn3.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(turn4.chat_draft["make"], "Tata")
        self.assertEqual(turn4.chat_draft["model"], "Nexon")
        self.assertEqual(turn4.chat_draft["vehicle_category"], "electric")
        self.assertEqual(turn4.chat_draft["category"], "VEHICLE_ISSUE")
        self.assertEqual(
            turn4.chat_draft["description"],
            "The brakes started squeaking loudly right after yesterday's inspection. "
            "Also the steering pulls left when braking.",
        )
        self.assertIn("your name", turn4.intake_response)

        # Metadata-only turn must preserve all previously collected complaint details.
        turn5 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="My name is Synthetic Customer and contact number is 5555551234.",
            context=None,
            previous_draft=turn4.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertIsNone(turn5.intake_response)
        self.assertEqual(
            turn5.request["complaint"]["description"],
            "The brakes started squeaking loudly right after yesterday's inspection. "
            "Also the steering pulls left when braking.",
        )
        self.assertEqual(turn5.request["complaint"]["make"], "Tata")
        self.assertEqual(turn5.request["complaint"]["model"], "Nexon")

    def test_missing_complaint_description_with_contact_only_is_rejected(self) -> None:
        turn1 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="I need to file a complaint.",
            context=None,
            previous_draft={},
            tools=self.tools,
        )
        turn2 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="My name is Synthetic Customer, contact 5555551234, I drive a Tata Nexon EV.",
            context=None,
            previous_draft=turn1.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertIsNone(turn2.request.get("complaint"))
        self.assertNotIn("description", turn2.chat_draft)
        self.assertIn("a description of the complaint", turn2.intake_response)

        # Even if generic placeholder text is passed in context, it is not accepted.
        turn3 = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="Please submit.",
            context=CustomerChatContext(
                requested_intent="complaint",
                customer_name="Synthetic Customer",
                contact_number="5555551234",
                vehicle_category="electric",
                make="Tata",
                model="Nexon EV",
                category="OTHER",
                description="I need to file a complaint.",
            ),
            previous_draft=turn2.chat_draft,
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertIsNone(turn3.request.get("complaint"))
        self.assertNotIn("description", turn3.chat_draft)
        self.assertIn("a description of the complaint", turn3.intake_response)

    def test_routing_distinguishes_faq_service_complaint_and_booking_questions(self) -> None:
        cases = [
            ("Where is your service centre?", "faq"),
            ("How does VoltCare AI handle booking confirmations?", "faq"),
            ("Can you explain your services before I book?", "service"),
            ("Do you repair conventional vehicles?", "service"),
            ("I am unhappy with your service.", "complaint"),
            ("I want to book a service appointment.", "booking"),
        ]
        for message, expected_intent in cases:
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=message,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(
                turn.request.get("requested_intent"),
                expected_intent,
                f"Failed for message: {message!r}",
            )
            if message == "Do you repair conventional vehicles?":
                self.assertEqual(
                    turn.request.get("service_query"),
                    {"vehicle_category": "conventional"},
                )

    def test_distinguishes_vehicle_problem_enquiries_from_service_complaints(self) -> None:
        cases = [
            ("My car is making a strange noise.", "enquiry"),
            ("My vehicle needs inspection.", "enquiry"),
            ("I need help repairing my vehicle.", "enquiry"),
            ("I am unhappy with your service.", "complaint"),
            ("My vehicle was not repaired properly.", "complaint"),
            ("I want to report poor service.", "complaint"),
        ]
        for message, expected_intent in cases:
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=message,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(
                turn.request.get("requested_intent"),
                expected_intent,
                f"Failed for message: {message!r}",
            )

    def test_service_question_is_not_trapped_by_pending_booking_draft(self) -> None:
        turn = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="What services do you offer?",
            context=None,
            previous_draft={"workflow": "booking"},
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(turn.request.get("requested_intent"), "service")
        self.assertIsNone(turn.intake_response)

    def test_battery_charging_issue_routes_to_enquiry_and_booking_omits_timezone(self) -> None:
        turn = prepare_customer_turn(
            conversation_id=self.conversation_id,
            message="my battery of vehicle is not charging fastly",
            context=None,
            previous_draft={"workflow": "booking"},
            tools=self.tools,
            previous_execution_status="needs_input",
        )
        self.assertEqual(turn.request.get("requested_intent"), "enquiry")
        self.assertNotIn("timezone", (turn.intake_response or "").casefold())

    def test_greetings_introduce_voltcare_without_collecting_details(self) -> None:
        for greeting in (
            "hello",
            "hi",
            "hello hello",
            "hey",
            "good morning",
            "good evening",
            "thanks",
            "thank you",
        ):
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=greeting,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertIsNone(turn.request.get("requested_intent"))
            self.assertIsNotNone(turn.intake_response)
            self.assertIn("VoltCare AI", turn.intake_response or "")
            self.assertNotIn("10-digit", turn.intake_response or "")

    def test_website_purpose_and_general_help_route_to_faq(self) -> None:
        from specialists.faq_knowledge import answer_configured_faq

        for question in (
            "What is the use of this website?",
            "What is VoltCare AI?",
            "What can I do here?",
            "How does this website help me?",
            "How can you help me?",
            "What is the purpose of this application?",
            "Can you help me?",
            "I need help with my car.",
        ):
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=question,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(turn.request.get("requested_intent"), "faq", question)
            faq_reply = answer_configured_faq(question, self.tools.list_configured_services())
            self.assertIn("VoltCare AI is an AI-powered vehicle service assistance platform", faq_reply)
            self.assertIn("owner approval", faq_reply)

    def test_unconfigured_home_service_and_hours_route_to_faq_unavailable(self) -> None:
        from specialists.faq_knowledge import answer_configured_faq

        for question in (
            "I want to know your working hours.",
            "Do you provide home service?",
        ):
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=question,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(turn.request.get("requested_intent"), "faq", question)
            faq_reply = answer_configured_faq(question, self.tools.list_configured_services())
            self.assertIn("don't have verified information", faq_reply)

    def test_service_response_formats_each_service_on_separate_bullet(self) -> None:
        from uuid import uuid4
        from backend.schemas import PublicServiceResponse
        from specialists.service_agent import handle_service

        sample_services = [
            PublicServiceResponse(
                id=uuid4(),
                service_code="EV-BATTERY",
                name="Battery check",
                vehicle_category="electric",
                description="Basic EV battery health check.",
                estimated_price_minor=80000,
                currency="INR",
                is_sample=True,
                active=True,
                configuration_source="sample",
            ),
            PublicServiceResponse(
                id=uuid4(),
                service_code="CONV-BRAKE",
                name="Brake inspection",
                vehicle_category="conventional",
                description="Basic brake system inspection.",
                estimated_price_minor=50000,
                currency="INR",
                is_sample=True,
                active=True,
                configuration_source="sample",
            ),
        ]
        tools_adapter = type(
            "ToolsAdapter",
            (),
            {"list_configured_services": lambda _s, _q=None: sample_services},
        )()
        result = handle_service("What services do you offer?", postgres_tools=tools_adapter)
        self.assertEqual(result["execution_status"], "completed")
        lines = result["agent_response"].splitlines()
        self.assertGreaterEqual(len(lines), 3)
        self.assertTrue(all(line.startswith("- ") for line in lines[1:]))
        self.assertIn("sample estimate; not a verified quotation", lines[1])

    def test_direct_complaints_route_to_complaint_without_requiring_service(self) -> None:
        for msg in (
            "I want to give a complaint.",
            "I have a complaint.",
            "I want to report an issue.",
            "I am unhappy with your service.",
            "I want to complain about my vehicle service.",
        ):
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=msg,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(turn.request.get("requested_intent"), "complaint", msg)
            self.assertNotIn("service_code", (turn.intake_response or ""))

    def test_service_and_ev_service_questions_route_and_handle_empty_catalogue(self) -> None:
        from specialists.service_agent import handle_service

        for msg in (
            "What services do you offer?",
            "Show me your services.",
            "What vehicle services are available?",
            "Do you provide EV services?",
        ):
            turn = prepare_customer_turn(
                conversation_id=self.conversation_id,
                message=msg,
                context=None,
                previous_draft={},
                tools=self.tools,
            )
            self.assertEqual(turn.request.get("requested_intent"), "service", msg)

        empty_tools = type(
            "EmptyTools",
            (),
            {"list_configured_services": lambda _s, _q=None: []},
        )()
        empty_result = handle_service("What services do you offer?", postgres_tools=empty_tools)
        self.assertEqual(empty_result["execution_status"], "completed")
        self.assertIn("No active services are configured", empty_result["agent_response"])


if __name__ == "__main__":
    unittest.main()
