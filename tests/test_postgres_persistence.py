import os
import re
import uuid
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from persistence.models import (
    AppointmentSlot,
    Base,
    Booking,
    BookingProposal,
    Customer,
    CustomerVehicle,
    OutboxEvent,
    OwnerAccount,
    Service,
    ServiceRequest,
    StatusHistory,
)
from persistence.postgres_storage import (
    InvalidInputError,
    MAX_OUTBOX_ATTEMPTS,
    PostgresStorage,
    SlotUnavailableError,
)


class PostgresPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_url = os.getenv("VOLTCARE_TEST_DATABASE_URL")
        if not test_url:
            raise unittest.SkipTest("Set VOLTCARE_TEST_DATABASE_URL to an isolated PostgreSQL test DB.")

        parsed_name = test_url.rsplit("/", 1)[-1].split("?", 1)[0]
        if not re.fullmatch(r"voltcare_stage1_test_[a-z0-9_]+", parsed_name):
            raise RuntimeError(
                "VOLTCARE_TEST_DATABASE_URL must target a database named "
                "voltcare_stage1_test_<suffix>."
            )

        cls.admin_engine = create_engine(test_url, pool_pre_ping=True, hide_parameters=True)
        cls.schema = "vc_test_" + uuid.uuid4().hex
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

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "engine", None) is not None:
            Base.metadata.drop_all(cls.engine)
            cls.engine.dispose()
        if getattr(cls, "admin_engine", None) is not None and getattr(cls, "schema", None):
            with cls.admin_engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{cls.schema}"'))
            cls.admin_engine.dispose()

    def setUp(self):
        with self.session_factory.begin() as session:
            for table in reversed(Base.metadata.sorted_tables):
                session.execute(delete(table))
        self.owner_id, self.customer_id, self.vehicle_id, self.service_id, self.slot_id = self._seed()

    def _seed(self):
        now = datetime.now(timezone.utc)
        owner = OwnerAccount(email="owner@example.test", password_hash="test-hash", is_authorized=True)
        customer = Customer(name="Synthetic Customer", contact_number="0000000000")
        service = Service(
            service_code="TEST-EV-CHECK",
            name="Test EV check",
            vehicle_category="electric",
            description="Synthetic test service",
            estimated_price_minor=10000,
            currency="INR",
            configuration_source="SAMPLE",
            is_sample=True,
        )
        with self.session_factory.begin() as session:
            session.add_all((owner, customer, service))
            session.flush()
            vehicle = CustomerVehicle(
                customer_id=customer.id,
                vehicle_category="electric",
                fuel_type=None,
                make="Test",
                model="EV",
            )
            slot = AppointmentSlot(
                slot_code="TEST-SLOT-1",
                service_id=service.id,
                vehicle_category="electric",
                starts_at=now + timedelta(days=14),
                ends_at=now + timedelta(days=14, hours=1),
                is_enabled=True,
                configuration_source="SAMPLE",
                is_sample=True,
            )
            session.add_all((vehicle, slot))
            session.flush()
            request = ServiceRequest(
                public_reference=uuid.uuid4().hex,
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                issue_description="Synthetic test request",
                status="ACCEPTED",
            )
            session.add(request)
            session.flush()
            proposal = BookingProposal(
                public_reference=uuid.uuid4().hex,
                service_request_id=request.id,
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                proposed_slot_id=slot.id,
                priority_category="NORMAL",
                priority_reason="Routine maintenance request",
                assessment_source="RULES",
                graph_thread_id="test-" + uuid.uuid4().hex,
                status="PENDING_OWNER_APPROVAL",
            )
            session.add(proposal)
            session.flush()
            identifiers = (owner.id, customer.id, vehicle.id, service.id, slot.id, request.id, proposal.id)
        (
            self.owner_id,
            self.customer_id,
            self.vehicle_id,
            self.service_id,
            self.slot_id,
            self.request_id,
            self.proposal_id,
        ) = identifiers
        return identifiers[:5]

    def test_service_acceptance_is_separate_from_booking(self):
        with self.session_factory.begin() as session:
            request = session.get(ServiceRequest, self.request_id)
            request.status = "PENDING_REVIEW"
        decision = self.storage.set_service_request_decision(
            self.request_id, "ACCEPTED", self.owner_id
        )
        self.assertEqual(decision, "ACCEPTED")
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select_count(Booking)), 0)
            self.assertEqual(session.scalar(select_count(OutboxEvent)), 1)

    def test_booking_approval_is_atomic_and_creates_resume_outbox_event(self):
        result = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        with self.session_factory() as session:
            booking = session.get(Booking, result.booking_id)
            proposal = session.get(BookingProposal, self.proposal_id)
            event = session.get(OutboxEvent, result.outbox_event_id)
            self.assertEqual(booking.status, "CONFIRMED")
            self.assertEqual(proposal.status, "APPROVED")
            self.assertEqual(event.status, "PENDING")
            self.assertEqual(event.payload["thread_id"], proposal.graph_thread_id)
            self.assertEqual(session.scalar(select_count(StatusHistory)), 2)

    def test_repeated_approval_returns_same_booking_and_outbox_event(self):
        first = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        second = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        self.assertEqual(first, second)
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select_count(Booking)), 1)
            self.assertEqual(session.scalar(select_count(OutboxEvent)), 1)

    def test_graph_proposal_creation_is_idempotent_for_same_thread_and_request(self):
        thread_id = "voltcare:customer:" + uuid.uuid4().hex
        start_at = datetime.now(timezone.utc) + timedelta(days=10)
        payload = {
            "customer_name": "Synthetic Retry Customer",
            "contact_number": "5555552222",
            "contact_email": "retry@example.test",
            "vehicle_category": "electric",
            "fuel_type": None,
            "make": "Synthetic",
            "model": "Test EV",
            "service_code": "TEST-EV-CHECK",
            "issue_description": "Synthetic retry-safe booking proposal.",
            "requested_start_at": start_at,
            "requested_end_at": start_at + timedelta(hours=1),
        }
        kwargs = {
            "priority_category": "NORMAL",
            "priority_reason": "Synthetic test request.",
            "graph_thread_id": thread_id,
        }

        first = self.storage.submit_booking_request(payload, **kwargs)
        second = self.storage.submit_booking_request(payload, **kwargs)

        self.assertEqual(first["booking_proposal_id"], second["booking_proposal_id"])
        self.assertEqual(first["booking_reference"], second["booking_reference"])
        with self.session_factory() as session:
            proposal_count = session.scalar(
                select(func.count())
                .select_from(BookingProposal)
                .where(BookingProposal.graph_thread_id == thread_id)
            )
            request_count = session.scalar(
                select(func.count())
                .select_from(ServiceRequest)
                .where(ServiceRequest.public_reference == first["service_request_reference"])
            )
            self.assertEqual(proposal_count, 1)
            self.assertEqual(request_count, 1)

        changed_payload = {**payload, "issue_description": "Different request."}
        with self.assertRaises(InvalidInputError):
            self.storage.submit_booking_request(changed_payload, **kwargs)

    def test_rejection_is_persisted_without_creating_a_booking(self):
        event_id = self.storage.reject_booking_proposal(
            self.proposal_id,
            self.owner_id,
            reason="Synthetic test rejection",
        )
        with self.session_factory() as session:
            proposal = session.get(BookingProposal, self.proposal_id)
            event = session.get(OutboxEvent, event_id)
            self.assertEqual(proposal.status, "REJECTED")
            self.assertEqual(event.payload["decision"], "REJECTED")
            self.assertEqual(session.scalar(select_count(Booking)), 0)

    def test_unavailable_slot_leaves_proposal_pending_and_creates_no_booking(self):
        with self.session_factory.begin() as session:
            slot = session.get(AppointmentSlot, self.slot_id)
            slot.starts_at = datetime.now(timezone.utc) - timedelta(hours=1)
        with self.assertRaises(SlotUnavailableError):
            self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        with self.session_factory() as session:
            self.assertEqual(session.get(BookingProposal, self.proposal_id).status, "PENDING_OWNER_APPROVAL")
            self.assertEqual(session.scalar(select_count(Booking)), 0)
            self.assertEqual(session.scalar(select_count(OutboxEvent)), 0)

    def test_outbox_reclaims_expired_lease_without_duplicate_event(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        first_claim = self.storage.claim_outbox_events("worker-a", lease_seconds=1)
        self.assertEqual(first_claim[0]["id"], approval.outbox_event_id)
        with self.session_factory.begin() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            event.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        second_claim = self.storage.claim_outbox_events("worker-b", lease_seconds=30)
        self.assertEqual(second_claim[0]["id"], approval.outbox_event_id)
        self.assertEqual(second_claim[0]["attempt_count"], 2)
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select_count(OutboxEvent)), 1)

    def test_outbox_claim_can_be_limited_to_booking_decision_events(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)

        claimed = self.storage.claim_outbox_events(
            "booking-worker",
            event_types={"booking.proposal_decided"},
        )

        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["id"], approval.outbox_event_id)
        self.assertEqual(claimed[0]["event_type"], "booking.proposal_decided")

    def test_concurrent_outbox_workers_cannot_claim_same_event(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        barrier = Barrier(2)

        def claim(worker_id):
            barrier.wait(timeout=10)
            return self.storage.claim_outbox_events(
                worker_id,
                event_types={"booking.proposal_decided"},
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(claim, ("worker-one", "worker-two")))

        claimed = [event for batch in results for event in batch]
        self.assertEqual([event["id"] for event in claimed], [approval.outbox_event_id])

    def test_outbox_lease_renewal_requires_current_worker(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        self.storage.claim_outbox_events("lease-owner", lease_seconds=30)

        self.assertFalse(
            self.storage.renew_outbox_event_lease(
                approval.outbox_event_id,
                "other-worker",
                lease_seconds=30,
            )
        )
        self.assertTrue(
            self.storage.renew_outbox_event_lease(
                approval.outbox_event_id,
                "lease-owner",
                lease_seconds=30,
            )
        )

    def test_expired_outbox_lease_at_retry_limit_is_dead_lettered(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        with self.session_factory.begin() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            event.status = "PROCESSING"
            event.lease_owner = "crashed-worker"
            event.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
            event.attempt_count = MAX_OUTBOX_ATTEMPTS

        claimed = self.storage.claim_outbox_events("recovery-worker")

        self.assertEqual(claimed, [])
        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.status, "DEAD")
            self.assertEqual(event.last_error_code, "OUTBOX_RETRY_EXHAUSTED")

    def test_failed_resume_is_retryable_and_does_not_store_error_details(self):
        approval = self.storage.approve_booking_proposal(self.proposal_id, self.owner_id)
        self.storage.claim_outbox_events("worker-a", lease_seconds=30)
        status = self.storage.retry_outbox_event(
            approval.outbox_event_id,
            "worker-a",
            "Customer phone 0000000000 caused failure",
        )
        self.assertEqual(status, "PENDING")
        with self.session_factory() as session:
            event = session.get(OutboxEvent, approval.outbox_event_id)
            self.assertEqual(event.last_error_code, "WORKFLOW_RESUME_FAILED")
            self.assertNotIn("0000000000", event.last_error_code)
            self.assertEqual(session.get(Booking, approval.booking_id).status, "CONFIRMED")

    def test_concurrent_proposals_cannot_reserve_the_same_slot(self):
        second_proposal_id = uuid.uuid4()
        with self.session_factory.begin() as session:
            session.add(
                BookingProposal(
                    id=second_proposal_id,
                    public_reference=uuid.uuid4().hex,
                    service_request_id=None,
                    customer_id=self.customer_id,
                    vehicle_id=self.vehicle_id,
                    service_id=self.service_id,
                    proposed_slot_id=self.slot_id,
                    priority_category="NORMAL",
                    priority_reason="Synthetic concurrent reservation test",
                    assessment_source="RULES",
                    graph_thread_id="test-" + uuid.uuid4().hex,
                    status="PENDING_OWNER_APPROVAL",
                )
            )

        barrier = Barrier(2)

        def approve(proposal_id):
            barrier.wait(timeout=10)
            try:
                self.storage.approve_booking_proposal(proposal_id, self.owner_id)
                return "approved"
            except SlotUnavailableError:
                return "unavailable"

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(approve, (self.proposal_id, second_proposal_id)))

        self.assertCountEqual(results, ["approved", "unavailable"])
        with self.session_factory() as session:
            self.assertEqual(session.scalar(select_count(Booking)), 1)

    def test_status_history_rejects_zero_or_multiple_entity_targets(self):
        with self.assertRaises(IntegrityError):
            with self.session_factory.begin() as session:
                session.add(
                    StatusHistory(
                        entity_type="SERVICE_REQUEST",
                        old_status="PENDING_REVIEW",
                        new_status="ACCEPTED",
                        actor_type="SYSTEM",
                    )
                )
        with self.assertRaises(IntegrityError):
            with self.session_factory.begin() as session:
                session.add(
                    StatusHistory(
                        entity_type="SERVICE_REQUEST",
                        service_request_id=self.request_id,
                        booking_id=uuid.uuid4(),
                        old_status="PENDING_REVIEW",
                        new_status="ACCEPTED",
                        actor_type="SYSTEM",
                    )
                )

    def test_invalid_sample_flag_and_configuration_source_are_rejected(self):
        with self.assertRaises(IntegrityError):
            with self.session_factory.begin() as session:
                session.add(
                    Service(
                        service_code="BAD-SAMPLE",
                        name="Invalid test row",
                        vehicle_category="electric",
                        description="Synthetic",
                        estimated_price_minor=100,
                        currency="INR",
                        configuration_source="SAMPLE",
                        is_sample=False,
                    )
                )


def select_count(model):
    return select(func.count()).select_from(model)


if __name__ == "__main__":
    unittest.main()
