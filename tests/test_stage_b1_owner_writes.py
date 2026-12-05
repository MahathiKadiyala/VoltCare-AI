from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient


@unittest.skipUnless(
    os.environ.get("VOLTCARE_STAGE12_TEST_DB") == "voltcare_stage12_test",
    "Run with VOLTCARE_STAGE12_TEST_DB=voltcare_stage12_test.",
)
class StageB1OwnerWriteTests(unittest.TestCase):
    def test_owner_enquiry_and_complaint_creation_auth_csrf_validation_and_persistence(self) -> None:
        from backend.main import app

        with TestClient(app) as client:
            origin = {"Origin": "http://localhost:5173"}

            # 1. Unauthorized access rejected (401)
            self.assertEqual(
                client.post(
                    "/api/owner/enquiries",
                    json={
                        "customer_name": "Stage B1 Test",
                        "contact_number": "9998887776",
                        "vehicle_category": "electric",
                        "make": "Tata",
                        "model": "Nexon EV",
                        "issue_description": "Slow charging",
                    },
                    headers=origin,
                ).status_code,
                401,
            )
            self.assertEqual(
                client.post(
                    "/api/owner/complaints",
                    json={
                        "customer_name": "Stage B1 Test",
                        "contact_number": "9998887776",
                        "vehicle_category": "electric",
                        "complaint_category": "delay",
                        "description": "Delayed update",
                    },
                    headers=origin,
                ).status_code,
                401,
            )

            # 2. Authenticate as disposable owner
            login = client.post(
                "/api/auth/login",
                json={"email": "stage12_owner@voltcare.local", "password": "Stage12Pass!234"},
                headers=origin,
            )
            self.assertEqual(login.status_code, 200)
            csrf = client.cookies.get("voltcare_owner_csrf") or ""
            authed = {**origin, "X-CSRF-Token": csrf}

            # 3. Missing CSRF rejected (403)
            self.assertEqual(
                client.post(
                    "/api/owner/enquiries",
                    json={
                        "customer_name": "Stage B1 Test",
                        "contact_number": "9998887776",
                        "vehicle_category": "electric",
                        "make": "Tata",
                        "model": "Nexon EV",
                        "issue_description": "Slow charging",
                    },
                    headers=origin,
                ).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    "/api/owner/complaints",
                    json={
                        "customer_name": "Stage B1 Test",
                        "contact_number": "9998887776",
                        "vehicle_category": "electric",
                        "complaint_category": "delay",
                        "description": "Delayed update",
                    },
                    headers=origin,
                ).status_code,
                403,
            )

            # 4. Invalid input rejected (422)
            self.assertEqual(
                client.post(
                    "/api/owner/enquiries",
                    json={"customer_name": "", "contact_number": "123"},
                    headers=authed,
                ).status_code,
                422,
            )
            self.assertEqual(
                client.post(
                    "/api/owner/complaints",
                    json={"customer_name": "", "contact_number": "123"},
                    headers=authed,
                ).status_code,
                422,
            )

            # 5. Valid creation & persistence retrieval
            enq_res = client.post(
                "/api/owner/enquiries",
                json={
                    "customer_name": "Stage B1 Demo",
                    "contact_number": "9998887776",
                    "vehicle_category": "electric",
                    "make": "Tata",
                    "model": "Nexon EV",
                    "service_code": "EV-BATTERY",
                    "issue_description": "Stage B1 manual enquiry test",
                },
                headers=authed,
            )
            self.assertEqual(enq_res.status_code, 201, enq_res.text)
            enq_ref = enq_res.json()["reference"]
            enquiries = client.get("/api/owner/enquiries").json()
            self.assertTrue(any(e["reference"] == enq_ref for e in enquiries))

            comp_res = client.post(
                "/api/owner/complaints",
                json={
                    "customer_name": "Stage B1 Demo",
                    "contact_number": "9998887776",
                    "vehicle_category": "electric",
                    "make": "Tata",
                    "model": "Nexon EV",
                    "category": "SERVICE_QUALITY",
                    "description": "Stage B1 manual complaint test",
                },
                headers=authed,
            )
            self.assertEqual(comp_res.status_code, 201, comp_res.text)
            comp_ref = comp_res.json()["reference"]
            complaints = client.get("/api/owner/complaints").json()
            self.assertTrue(any(c["reference"] == comp_ref for c in complaints))


if __name__ == "__main__":
    unittest.main()
