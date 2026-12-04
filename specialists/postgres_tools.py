from __future__ import annotations

from uuid import UUID

from backend.booking_rules import assess_booking_priority
from backend.schemas import (
    BookingRequestCreate,
    ComplaintCreate,
    EnquiryCreate,
    PublicServiceResponse,
)
from persistence.postgres_storage import PostgresStorage
from specialists.contracts import (
    AgentActivityRecord,
    ComplaintCreationResult,
    EnquiryCreationResult,
    FaqQuery,
    OwnerApprovalReference,
    ServiceQuery,
)
from specialists.faq_knowledge import answer_configured_faq


class PostgresAgentTools:
    """Typed agent operations backed only by the PostgreSQL persistence layer."""

    def __init__(self, storage: PostgresStorage):
        if not isinstance(storage, PostgresStorage):
            raise TypeError("PostgresAgentTools requires PostgresStorage.")
        self._storage = storage

    @property
    def storage(self) -> PostgresStorage:
        return self._storage

    def list_configured_services(
        self,
        query: ServiceQuery | None = None,
    ) -> list[PublicServiceResponse]:
        services = self._storage.list_services(active_only=True)
        if query is None:
            return [PublicServiceResponse.model_validate(item) for item in services]

        if query.service_code is not None:
            services = [
                item for item in services
                if item["service_code"] == query.service_code
            ]
        if query.vehicle_category is not None:
            services = [
                item for item in services
                if item["vehicle_category"] == query.vehicle_category
            ]
        return [PublicServiceResponse.model_validate(item) for item in services]

    def get_configured_faqs(self, query: FaqQuery) -> str:
        services = self.list_configured_services()
        return answer_configured_faq(query.query, services)

    def create_enquiry(
        self,
        payload: EnquiryCreate | dict[str, object],
    ) -> EnquiryCreationResult:
        enquiry = EnquiryCreate.model_validate(payload)
        result = self._storage.submit_enquiry(enquiry.model_dump(mode="python"))
        return EnquiryCreationResult(
            reference=result["enquiry_reference"],
            service_request_reference=result["service_request_reference"],
            status=result["status"],
            estimated_price_minor=result["estimated_price_minor"],
            currency=result["currency"],
            estimate_is_sample=result["estimate_is_sample"],
        )

    def propose_booking(
        self,
        payload: BookingRequestCreate | dict[str, object],
        *,
        graph_thread_id: str | None = None,
    ) -> OwnerApprovalReference:
        booking = BookingRequestCreate.model_validate(payload)
        priority, reason = assess_booking_priority(booking.issue_description)
        result = self._storage.submit_booking_request(
            booking.model_dump(mode="python"),
            priority_category=priority,
            priority_reason=reason,
            graph_thread_id=graph_thread_id,
        )
        return OwnerApprovalReference(
            proposal_reference=result["booking_reference"],
            proposal_id=result.get("booking_proposal_id"),
            service_request_reference=result["service_request_reference"],
            status=result["status"],
            proposed_slot_starts_at=result["proposed_slot_starts_at"],
            is_sample_slot=result["is_sample_slot"],
            is_sample_estimate=result["is_sample_estimate"],
        )

    def create_complaint(
        self,
        payload: ComplaintCreate | dict[str, object],
    ) -> ComplaintCreationResult:
        complaint = ComplaintCreate.model_validate(payload)
        result = self._storage.submit_complaint(complaint.model_dump(mode="python"))
        return ComplaintCreationResult(
            reference=result["reference"],
            status=result["status"],
        )

    def record_activity(self, record: AgentActivityRecord) -> UUID:
        return self._storage.record_agent_activity(
            conversation_id=str(record.conversation_id),
            agent_name=record.agent_name,
            intent=record.intent,
            execution_status=record.execution_status,
            duration_ms=record.duration_ms,
        )
