from __future__ import annotations

import os
import re
import uuid
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.orm import sessionmaker

from backend.core.config import Settings
from backend.core.security import hash_password, hash_token
from backend.main import create_app
from persistence.models import (
    AppointmentSlot,
    Base,
    Booking,
    BookingProposal,
    Complaint,
    Enquiry,
    OwnerAccount,
    OwnerSession,
    Service,
    ServiceRequest,
)
from persistence.postgres_storage import PostgresStorage


class BackendApiTests(unittest.TestCase):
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
                "Backend tests require an isolated database named "
                "voltcare_stage1_test_<suffix>."
            )

        cls.admin_engine = create_engine(
            test_url,
            pool_pre_ping=True,
            hide_parameters=True,
        )
        cls.schema = "vc_api_test_" + uuid.uuid4().hex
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
        cls.settings = Settings(
            environment="test",
            cors_allowed_origins=("http://localhost:5173",),
            owner_session_ttl_hours=1,
            owner_cookie_secure=False,
            owner_session_cookie_name="voltcare_test_session",
            owner_csrf_cookie_name="voltcare_test_csrf",
        )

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
        now = datetime.now(timezone.utc)
        owner = OwnerAccount(
            email="owner@example.test",
            password_hash=hash_password("Synthetic-test-password-123!"),
            is_authorized=True,
        )
        service = Service(
            service_code="TEST-GENERAL",
            name="Synthetic general service",
            vehicle_category="conventional",
            description="Synthetic service description for integration tests.",
            estimated_price_minor=125000,
            currency="INR",
            configuration_source="SAMPLE",
            is_sample=True,
        )
        with self.session_factory.begin() as session:
            session.add_all((owner, service))
            session.flush()
            slot = AppointmentSlot(
                slot_code="TEST-SLOT",
                service_id=service.id,
                vehicle_category="conventional",
                starts_at=now + timedelta(days=4),
                ends_at=now + timedelta(days=4, hours=1),
                is_enabled=True,
                configuration_source="SAMPLE",
                is_sample=True,
            )
            session.add(slot)
            session.flush()
            self.owner_id = owner.id
            self.service_id = service.id
            self.slot_id = slot.id
        self.app = create_app(storage=self.storage, settings=self.settings)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()

    def customer_payload(self) -> dict[str, object]:
        return {
            "customer_name": "Synthetic Customer",
            "contact_number": "5555551234",
            "contact_email": "customer@example.test",
            "vehicle_category": "conventional",
            "fuel_type": "petrol",
            "make": "Synthetic",
            "model": "Testcar",
        }

    def login(self):
        return self.client.post(
            "/api/auth/login",
            json={
                "email": "owner@example.test",
                "password": "Synthetic-test-password-123!",
            },
        )

    def csrf_headers(self, login_response) -> dict[str, str]:
        return {"X-CSRF-Token": login_response.json()["csrf_token"]}

    def test_application_health_and_public_services(self) -> None:
        health = self.client.get("/api/health")
        services = self.client.get("/api/public/services")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(services.status_code, 200)
        self.assertTrue(services.json()[0]["is_sample"])
        self.assertEqual(services.json()[0]["estimated_price_minor"], 125000)

    def test_enquiry_submission_is_customer_safe_and_persisted(self) -> None:
        response = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("5555551234", response.text)
        self.assertNotIn("Synthetic Customer", response.text)
        self.assertEqual(response.json()["status"], "PENDING_REVIEW")
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(Enquiry)).all()), 1)
            self.assertEqual(len(session.scalars(select(ServiceRequest)).all()), 1)

    def test_booking_request_requires_acceptance_before_owner_approval(self) -> None:
        response = self.client.post(
            "/api/public/booking-requests",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Routine brake inspection.",
                "requested_start_at": (
                    datetime.now(timezone.utc) + timedelta(days=2)
                ).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.json()["confirmed"])
        self.assertEqual(response.json()["status"], "PENDING_OWNER_APPROVAL")
        login = self.login()
        self.assertEqual(login.status_code, 200)
        owner_headers = self.csrf_headers(login)
        request = self.client.get("/api/owner/service-requests").json()[0]
        approval = self.client.post(
            f"/api/owner/booking-proposals/{self.client.get('/api/owner/booking-proposals').json()[0]['id']}/decision",
            json={"decision": "APPROVE"},
            headers=owner_headers,
        )
        self.assertEqual(approval.status_code, 409)
        accepted = self.client.patch(
            f"/api/owner/service-requests/{request['id']}/status",
            json={"status": "ACCEPTED"},
            headers=owner_headers,
        )
        self.assertEqual(accepted.status_code, 200)
        approval = self.client.post(
            f"/api/owner/booking-proposals/{self.client.get('/api/owner/booking-proposals').json()[0]['id']}/decision",
            json={"decision": "APPROVE"},
            headers=owner_headers,
        )
        self.assertEqual(approval.status_code, 200)
        self.assertEqual(approval.json()["outbox_status"], "PENDING")
        self.assertEqual(approval.json()["workflow_resumption"], "DEFERRED")
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(Booking)).all()), 1)

    def test_customer_cannot_approve_booking_proposal(self) -> None:
        response = self.client.post(
            "/api/public/booking-requests",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Routine brake inspection.",
                "requested_start_at": (
                    datetime.now(timezone.utc) + timedelta(days=2)
                ).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 201)
        with self.session_factory() as session:
            proposal = session.scalar(select(BookingProposal))
            self.assertIsNotNone(proposal)
            proposal_id = proposal.id

        decision = self.client.post(
            f"/api/owner/booking-proposals/{proposal_id}/decision",
            json={"decision": "APPROVE"},
        )

        self.assertEqual(decision.status_code, 401)
        with self.session_factory() as session:
            self.assertEqual(
                session.get(BookingProposal, proposal_id).status,
                "PENDING_OWNER_APPROVAL",
            )
            self.assertEqual(len(session.scalars(select(Booking)).all()), 0)

    def test_booking_without_configured_slot_is_saved_as_waiting(self) -> None:
        response = self.client.post(
            "/api/public/booking-requests",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Routine vehicle inspection.",
                "requested_start_at": (
                    datetime.now(timezone.utc) + timedelta(days=30)
                ).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "AWAITING_AVAILABILITY")
        self.assertIsNone(response.json()["proposed_slot_starts_at"])
        self.assertIn("No appointment is reserved", response.json()["message"])
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(BookingProposal)).all()), 1)
            self.assertEqual(len(session.scalars(select(Booking)).all()), 0)

    def test_owner_can_update_service_progress_through_allowed_transitions(self) -> None:
        enquiry = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        self.assertEqual(enquiry.status_code, 201)
        login = self.login()
        request = self.client.get("/api/owner/service-requests").json()[0]
        endpoint = f"/api/owner/service-requests/{request['id']}/status"
        headers = self.csrf_headers(login)
        self.assertEqual(
            self.client.patch(
                endpoint, json={"status": "ACCEPTED"}, headers=headers
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                endpoint, json={"status": "IN_PROGRESS"}, headers=headers
            ).status_code,
            200,
        )
        completed = self.client.patch(
            endpoint,
            json={"status": "COMPLETED"},
            headers=headers,
        )
        self.assertEqual(completed.status_code, 200)

    def test_owner_can_reschedule_a_booking_to_an_available_configured_slot(self) -> None:
        submitted = self.client.post(
            "/api/public/booking-requests",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Routine brake inspection.",
                "requested_start_at": (
                    datetime.now(timezone.utc) + timedelta(days=2)
                ).isoformat(),
            },
        )
        self.assertEqual(submitted.status_code, 201)
        login = self.login()
        headers = self.csrf_headers(login)
        service_request = self.client.get("/api/owner/service-requests").json()[0]
        self.client.patch(
            f"/api/owner/service-requests/{service_request['id']}/status",
            json={"status": "ACCEPTED"},
            headers=headers,
        )
        proposal = self.client.get("/api/owner/booking-proposals").json()[0]
        approved = self.client.post(
            f"/api/owner/booking-proposals/{proposal['id']}/decision",
            json={"decision": "APPROVE"},
            headers=headers,
        )
        self.assertEqual(approved.status_code, 200)
        booking = self.client.get("/api/owner/bookings").json()[0]
        new_slot = self.client.post(
            "/api/owner/slots",
            json={
                "slot_code": "TEST-RESCHEDULE",
                "service_code": "TEST-GENERAL",
                "starts_at": (
                    datetime.now(timezone.utc) + timedelta(days=8)
                ).isoformat(),
                "ends_at": (
                    datetime.now(timezone.utc) + timedelta(days=8, hours=1)
                ).isoformat(),
            },
            headers=headers,
        )
        self.assertEqual(new_slot.status_code, 201)
        rescheduled = self.client.post(
            f"/api/owner/bookings/{booking['id']}/reschedule",
            json={"slot_id": new_slot.json()["id"]},
            headers=headers,
        )
        self.assertEqual(rescheduled.status_code, 200)
        self.assertEqual(rescheduled.json()["status"], "CONFIRMED")
        self.assertEqual(
            datetime.fromisoformat(rescheduled.json()["starts_at"]),
            datetime.fromisoformat(new_slot.json()["starts_at"]),
        )

    def test_complaint_submission_does_not_claim_resolution(self) -> None:
        response = self.client.post(
            "/api/public/complaints",
            json={
                **self.customer_payload(),
                "category": "SERVICE_QUALITY",
                "description": "The repair did not address the reported issue.",
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "OPEN")
        self.assertIn("not marked resolved", response.json()["message"])
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(Complaint)).all()), 1)

    def test_owner_login_cookie_and_session_persistence(self) -> None:
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.assertNotIn("voltcare_test_session", response.text)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(OwnerSession)).all()), 1)

    def test_invalid_owner_credentials_are_generic(self) -> None:
        response = self.client.post(
            "/api/auth/login",
            json={"email": "owner@example.test", "password": "wrong-password"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "Invalid email or password.")
        self.assertNotIn("owner@example.test", response.text)

    def test_session_expiration_revokes_access(self) -> None:
        self.assertEqual(self.login().status_code, 200)
        session_token = self.client.cookies.get("voltcare_test_session")
        with self.session_factory.begin() as session:
            owner_session = session.scalar(
                select(OwnerSession).where(
                    OwnerSession.token_hash == hash_token(session_token)
                )
            )
            owner_session.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
            owner_session.last_seen_at = owner_session.created_at
            owner_session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertEqual(self.client.get("/api/owner/dashboard").status_code, 401)

    def test_logout_revokes_server_session(self) -> None:
        login = self.login()
        response = self.client.post(
            "/api/auth/logout",
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get("/api/owner/dashboard").status_code, 401)
        with self.session_factory() as session:
            stored_session = session.scalar(select(OwnerSession))
            self.assertIsNotNone(stored_session.revoked_at)

    def test_owner_routes_reject_unauthenticated_requests(self) -> None:
        response = self.client.get("/api/owner/enquiries")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("Synthetic Customer", response.text)

    def test_authorized_owner_can_access_private_customer_records(self) -> None:
        self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        self.assertEqual(self.login().status_code, 200)
        response = self.client.get("/api/owner/enquiries")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["contact_number"], "5555551234")

    def test_csrf_required_for_owner_changes(self) -> None:
        submitted = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        login = self.login()
        enquiry_id = self.client.get("/api/owner/enquiries").json()[0]["id"]
        endpoint = f"/api/owner/enquiries/{enquiry_id}/status"
        body = {"status": "ACCEPTED"}
        self.assertEqual(
            self.client.patch(endpoint, json=body).status_code,
            403,
        )
        response = self.client.patch(
            endpoint,
            json=body,
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 200)

    def test_login_rate_limit_activates(self) -> None:
        last_response = None
        for _ in range(6):
            last_response = self.client.post(
                "/api/auth/login",
                json={
                    "email": "owner@example.test",
                    "password": "wrong-password",
                },
            )
        self.assertEqual(last_response.status_code, 429)
        self.assertIn("Retry-After", last_response.headers)

    def test_invalid_complaint_status_transition_is_rejected(self) -> None:
        complaint = self.client.post(
            "/api/public/complaints",
            json={
                **self.customer_payload(),
                "category": "OTHER",
                "description": "Synthetic complaint for transition checks.",
            },
        )
        self.assertEqual(complaint.status_code, 201)
        login = self.login()
        complaint_id = self.client.get("/api/owner/complaints").json()[0]["id"]
        response = self.client.patch(
            f"/api/owner/complaints/{complaint_id}/status",
            json={"status": "RESOLVED"},
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 409)

    def test_public_responses_do_not_expose_private_customer_data(self) -> None:
        response = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("contact_number", response.json())
        self.assertNotIn("customer_name", response.json())
        self.assertEqual(self.client.get("/api/public/enquiries").status_code, 405)

    def test_tracking_fails_closed_without_delivery_provider(self) -> None:
        response = self.client.post(
            "/api/public/tracking/request-code",
            json={"reference": "ABCDEFGH1234", "contact_number": "5555551234"},
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn("unavailable", response.json()["detail"])

    def test_tracking_rate_limit_applies_before_unavailable_response(self) -> None:
        payload = {"reference": "ABCDEFGH1234", "contact_number": "5555551234"}
        responses = [
            self.client.post("/api/public/tracking/request-code", json=payload)
            for _ in range(6)
        ]
        self.assertEqual([response.status_code for response in responses[:5]], [503] * 5)
        self.assertEqual(responses[5].status_code, 429)

    def test_public_submission_rate_limit_is_enforced(self) -> None:
        payload = {
            **self.customer_payload(),
            "category": "OTHER",
            "description": "Synthetic customer complaint for API rate testing.",
        }
        responses = [
            self.client.post("/api/public/complaints", json=payload)
            for _ in range(11)
        ]
        self.assertEqual([response.status_code for response in responses[:10]], [201] * 10)
        self.assertEqual(responses[10].status_code, 429)

    def test_invalid_status_input_is_rejected_by_schema(self) -> None:
        login = self.login()
        response = self.client.patch(
            f"/api/owner/service-requests/{uuid.uuid4()}/status",
            json={"status": "DELETE"},
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("input", response.json()["detail"][0])

    def test_invalid_contact_and_vehicle_service_mismatch_are_rejected(self) -> None:
        invalid_contact = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "contact_number": "not-a-phone",
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        mismatch = self.client.post(
            "/api/public/enquiries",
            json={
                **self.customer_payload(),
                "vehicle_category": "electric",
                "fuel_type": None,
                "service_code": "TEST-GENERAL",
                "issue_description": "Please inspect the brakes.",
            },
        )
        self.assertEqual(invalid_contact.status_code, 422)
        self.assertEqual(mismatch.status_code, 422)
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(Enquiry)).all()), 0)

    def test_owner_service_price_change_converts_sample_to_business_configuration(self) -> None:
        login = self.login()
        service = self.client.get("/api/owner/services").json()[0]
        response = self.client.patch(
            f"/api/owner/services/{service['id']}",
            json={"estimated_price_minor": 140000},
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["is_sample"])
        self.assertEqual(response.json()["configuration_source"], "BUSINESS")
        self.assertEqual(response.json()["estimated_price_minor"], 140000)

    def test_owner_service_description_change_keeps_sample_price_label(self) -> None:
        login = self.login()
        service = self.client.get("/api/owner/services").json()[0]
        response = self.client.patch(
            f"/api/owner/services/{service['id']}",
            json={"description": "Updated sample service description."},
            headers=self.csrf_headers(login),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["is_sample"])
        self.assertEqual(response.json()["configuration_source"], "SAMPLE")

    def test_large_request_body_is_rejected(self) -> None:
        response = self.client.post(
            "/api/public/complaints",
            content=b"x" * 70000,
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 413)

    def test_generic_placeholder_complaint_description_is_rejected(self) -> None:
        for placeholder in (
            "I need to file a complaint.",
            "File a complaint",
            "Please record my complaint.",
        ):
            response = self.client.post(
                "/api/public/complaints",
                json={
                    **self.customer_payload(),
                    "category": "OTHER",
                    "description": placeholder,
                },
            )
            self.assertEqual(response.status_code, 422, placeholder)
        with self.session_factory() as session:
            self.assertEqual(len(session.scalars(select(Complaint)).all()), 0)


if __name__ == "__main__":
    unittest.main()
