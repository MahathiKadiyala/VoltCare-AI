from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any, Callable, Literal

from backend.customer_graph import CustomerGraphRuntime
from persistence.postgres_storage import PostgresStorage, RecordNotFoundError

logger = logging.getLogger("voltcare.outbox")


class OutboxDispatchError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class BookingDecisionOutboxWorker:
    def __init__(
        self,
        storage: PostgresStorage,
        graph_provider: Callable[[], CustomerGraphRuntime],
        *,
        poll_interval: float = 1.0,
        lease_seconds: int = 60,
        batch_size: int = 1,
    ):
        if poll_interval <= 0 or lease_seconds <= 0 or batch_size <= 0:
            raise ValueError("Worker polling, lease and batch settings must be positive.")
        self._storage = storage
        self._graph_provider = graph_provider
        self._poll_interval = poll_interval
        self._lease_seconds = lease_seconds
        self._batch_size = batch_size
        self._worker_id = uuid.uuid4().hex

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.to_thread(self.dispatch_once)
            except Exception as error:
                logger.error("Outbox polling failed (%s)", type(error).__name__)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._poll_interval,
                )
            except asyncio.TimeoutError:
                pass

    def dispatch_once(self) -> int:
        events = self._storage.claim_outbox_events(
            self._worker_id,
            limit=self._batch_size,
            lease_seconds=self._lease_seconds,
            event_types={"booking.proposal_decided"},
        )
        for event in events:
            self._process_claimed_event(event)
        return len(events)

    def _process_claimed_event(self, event: dict[str, Any]) -> None:
        stop_heartbeat = threading.Event()
        lease_lost = threading.Event()

        def renew_lease() -> None:
            interval = max(0.1, self._lease_seconds / 3)
            while not stop_heartbeat.wait(interval):
                try:
                    renewed = self._storage.renew_outbox_event_lease(
                        event["id"],
                        self._worker_id,
                        self._lease_seconds,
                    )
                except Exception as error:
                    logger.warning(
                        "Outbox lease renewal failed (%s)",
                        type(error).__name__,
                    )
                    continue
                if not renewed:
                    lease_lost.set()
                    return

        heartbeat = threading.Thread(
            target=renew_lease,
            name="voltcare-outbox-lease",
            daemon=True,
        )
        heartbeat.start()
        try:
            self._dispatch_event(event)
            if lease_lost.is_set():
                raise OutboxDispatchError("OUTBOX_LEASE_LOST")
            self._storage.complete_outbox_event(event["id"], self._worker_id)
        except OutboxDispatchError as error:
            self._retry_event(event["id"], error.code)
        except Exception as error:
            logger.error(
                "Outbox workflow failed (%s)",
                type(error).__name__,
            )
            self._retry_event(event["id"], "WORKFLOW_RESUME_FAILED")
        finally:
            stop_heartbeat.set()
            heartbeat.join(timeout=1)

    def _dispatch_event(self, event: dict[str, Any]) -> None:
        payload = event.get("payload")
        if (
            event.get("event_type") != "booking.proposal_decided"
            or event.get("aggregate_type") != "BOOKING_PROPOSAL"
            or not isinstance(payload, dict)
        ):
            raise OutboxDispatchError("INVALID_OUTBOX_EVENT")

        proposal_id = payload.get("proposal_id")
        thread_id = payload.get("thread_id")
        raw_decision = payload.get("decision")
        booking_id = payload.get("booking_id")
        if raw_decision == "APPROVED":
            decision: Literal["APPROVED", "REJECTED"] = "APPROVED"
        elif raw_decision == "REJECTED":
            decision = "REJECTED"
        else:
            raise OutboxDispatchError("INVALID_BOOKING_DECISION")
        try:
            parsed_proposal_id = uuid.UUID(str(proposal_id))
            parsed_booking_id = uuid.UUID(str(booking_id)) if booking_id else None
            CustomerGraphRuntime.validate_thread_id(thread_id)
        except (ValueError, TypeError, AttributeError):
            raise OutboxDispatchError("INVALID_WORKFLOW_REFERENCE") from None
        if str(event.get("aggregate_id")) != str(parsed_proposal_id):
            raise OutboxDispatchError("INVALID_WORKFLOW_REFERENCE")
        if decision == "APPROVED" and parsed_booking_id is None:
            raise OutboxDispatchError("INVALID_WORKFLOW_REFERENCE")
        if decision == "REJECTED" and parsed_booking_id is not None:
            raise OutboxDispatchError("INVALID_WORKFLOW_REFERENCE")

        try:
            proposal = self._storage.get_booking_proposal_workflow(parsed_proposal_id)
        except RecordNotFoundError:
            raise OutboxDispatchError("PROPOSAL_NOT_FOUND") from None
        if (
            proposal["status"] != decision
            or proposal["graph_thread_id"] != thread_id
            or (
                str(proposal["booking_id"])
                if proposal["booking_id"] is not None
                else None
            )
            != (str(parsed_booking_id) if parsed_booking_id is not None else None)
        ):
            raise OutboxDispatchError("DECISION_STATE_MISMATCH")

        graph = self._graph_provider()
        graph.resume_booking_decision(
            thread_id,
            proposal_id=str(parsed_proposal_id),
            decision=decision,
            booking_id=str(parsed_booking_id) if parsed_booking_id is not None else None,
            storage=self._storage,
        )

    def _retry_event(self, event_id: uuid.UUID, error_code: str) -> None:
        try:
            status = self._storage.retry_outbox_event(
                event_id,
                self._worker_id,
                error_code,
            )
            logger.warning("Outbox event deferred (%s)", status)
        except Exception as error:
            logger.error("Could not update outbox retry state (%s)", type(error).__name__)
