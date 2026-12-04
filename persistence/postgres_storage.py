import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from persistence.models import (
    AppointmentSlot,
    AgentActivity,
    Booking,
    BookingProposal,
    Complaint,
    Customer,
    CustomerVehicle,
    Enquiry,
    OutboxEvent,
    OwnerAccount,
    OwnerSession,
    Service,
    ServiceRequest,
    StatusHistory,
)

MAX_OUTBOX_ATTEMPTS = 8
ERROR_CODE_PATTERN = re.compile(r"^[A-Z0-9_]{1,64}$")


class InvalidTransitionError(ValueError):
    """Raised when a requested status change is not allowed."""


class SlotUnavailableError(ValueError):
    """Raised when a proposed appointment slot cannot be reserved."""


class RecordNotFoundError(LookupError):
    """Raised when a requested business record does not exist."""


class InvalidInputError(ValueError):
    """Raised when a validly-shaped request conflicts with configured business data."""


class BookingProposalConflictError(InvalidInputError):
    """Raised when a conversation already has a different booking proposal."""


@dataclass(frozen=True)
class BookingApproval:
    booking_id: uuid.UUID | None
    outbox_event_id: uuid.UUID


@dataclass(frozen=True)
class OwnerCredentials:
    owner_id: uuid.UUID
    email: str
    password_hash: str
    is_authorized: bool


@dataclass(frozen=True)
class OwnerSessionRecord:
    session_id: uuid.UUID
    owner_id: uuid.UUID
    email: str
    csrf_token_hash: str
    expires_at: datetime


class PostgresStorage:
    """Additive PostgreSQL operations; does not replace the SQLite adapter."""

    def __init__(self, session_factory: sessionmaker[Session]):
        self._session_factory = session_factory

    def health_check(self) -> bool:
        with self._session_factory() as session:
            session.execute(select(1))
        return True

    def list_services(self, active_only: bool = True) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            statement = select(Service).order_by(Service.vehicle_category, Service.name)
            if active_only:
                statement = statement.where(Service.is_active.is_(True))
            services = session.scalars(statement).all()
            return [
                {
                    "id": item.id,
                    "service_code": item.service_code,
                    "name": item.name,
                    "vehicle_category": item.vehicle_category,
                    "description": item.description,
                    "estimated_price_minor": item.estimated_price_minor,
                    "currency": item.currency,
                    "is_sample": item.is_sample,
                    "configuration_source": item.configuration_source,
                    "is_active": item.is_active,
                }
                for item in services
            ]

    def list_slots(self) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(AppointmentSlot, Service.service_code)
                .outerjoin(Service, AppointmentSlot.service_id == Service.id)
                .order_by(AppointmentSlot.starts_at)
            ).all()
            active_bookings = {
                row[0]
                for row in session.execute(
                    select(Booking.slot_id).where(
                        Booking.status.in_(
                            ("CONFIRMED", "RESCHEDULE_PENDING", "IN_PROGRESS", "COMPLETED")
                        )
                    )
                ).all()
            }
            return [
                {
                    "id": slot.id,
                    "slot_code": slot.slot_code,
                    "service_code": service_code,
                    "vehicle_category": slot.vehicle_category,
                    "starts_at": slot.starts_at,
                    "ends_at": slot.ends_at,
                    "is_enabled": slot.is_enabled,
                    "is_booked": slot.id in active_bookings,
                    "is_sample": slot.is_sample,
                    "configuration_source": slot.configuration_source,
                }
                for slot, service_code in rows
            ]

    def submit_enquiry(self, request_data: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            service = self._find_active_service(
                session,
                request_data["service_code"],
                request_data["vehicle_category"],
            )
            customer, vehicle = self._create_customer_vehicle(session, request_data)
            enquiry = Enquiry(
                id=uuid.uuid4(),
                public_reference=secrets.token_urlsafe(18),
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                issue_description=request_data["issue_description"],
                status="SUBMITTED",
            )
            service_request = ServiceRequest(
                public_reference=secrets.token_urlsafe(18),
                enquiry_id=enquiry.id,
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                issue_description=request_data["issue_description"],
                preferred_date=request_data.get("preferred_date"),
                estimated_price_minor=service.estimated_price_minor,
                estimate_is_sample=service.is_sample,
                status="PENDING_REVIEW",
            )
            session.add_all((enquiry, service_request))
            session.flush()
            session.add_all(
                (
                    StatusHistory(
                        entity_type="ENQUIRY",
                        enquiry_id=enquiry.id,
                        new_status="SUBMITTED",
                        actor_type="CUSTOMER",
                    ),
                    StatusHistory(
                        entity_type="SERVICE_REQUEST",
                        service_request_id=service_request.id,
                        new_status="PENDING_REVIEW",
                        actor_type="CUSTOMER",
                    ),
                )
            )
            result = {
                "enquiry_id": enquiry.id,
                "enquiry_reference": enquiry.public_reference,
                "service_request_id": service_request.id,
                "service_request_reference": service_request.public_reference,
                "status": service_request.status,
                "estimated_price_minor": service.estimated_price_minor,
                "currency": service.currency,
                "estimate_is_sample": service.is_sample,
            }
        return result

    def submit_booking_request(
        self,
        request_data: dict[str, Any],
        *,
        priority_category: str,
        priority_reason: str,
        graph_thread_id: str | None = None,
    ) -> dict[str, Any]:
        if graph_thread_id is not None and (
            not graph_thread_id.strip() or len(graph_thread_id) > 200
        ):
            raise ValueError("A valid graph thread ID is required.")
        with self._session_factory.begin() as session:
            if graph_thread_id is not None:
                existing = session.execute(
                    select(
                        BookingProposal,
                        ServiceRequest,
                        Customer,
                        CustomerVehicle,
                        Service,
                        AppointmentSlot,
                    )
                    .join(
                        ServiceRequest,
                        ServiceRequest.id == BookingProposal.service_request_id,
                    )
                    .join(Customer, Customer.id == BookingProposal.customer_id)
                    .join(CustomerVehicle, CustomerVehicle.id == BookingProposal.vehicle_id)
                    .join(Service, Service.id == BookingProposal.service_id)
                    .outerjoin(
                        AppointmentSlot,
                        AppointmentSlot.id == BookingProposal.proposed_slot_id,
                    )
                    .where(BookingProposal.graph_thread_id == graph_thread_id)
                    .with_for_update(of=BookingProposal)
                ).first()
                if existing is not None:
                    proposal, service_request, customer, vehicle, existing_service, slot = existing
                    same_request = (
                        proposal.status
                        in {"PENDING_OWNER_APPROVAL", "AWAITING_AVAILABILITY"}
                        and service_request.issue_description
                        == request_data["issue_description"]
                        and proposal.requested_start_at
                        == request_data["requested_start_at"]
                        and proposal.requested_end_at
                        == request_data.get("requested_end_at")
                        and customer.name == request_data["customer_name"]
                        and customer.contact_number == request_data["contact_number"]
                        and customer.contact_email == request_data.get("contact_email")
                        and vehicle.vehicle_category == request_data["vehicle_category"]
                        and vehicle.fuel_type == request_data.get("fuel_type")
                        and vehicle.make == request_data["make"]
                        and vehicle.model == request_data["model"]
                        and existing_service.service_code == request_data["service_code"]
                        and existing_service.vehicle_category
                        == request_data["vehicle_category"]
                    )
                    if not same_request:
                        raise BookingProposalConflictError(
                            "A booking proposal already exists for this conversation."
                        )
                    return {
                        "booking_proposal_id": proposal.id,
                        "booking_reference": proposal.public_reference,
                        "service_request_reference": service_request.public_reference,
                        "status": proposal.status,
                        "proposed_slot_starts_at": slot.starts_at if slot else None,
                        "is_sample_slot": slot.is_sample if slot else None,
                        "is_sample_estimate": existing_service.is_sample,
                    }
            service = self._find_active_service(
                session,
                request_data["service_code"],
                request_data["vehicle_category"],
            )
            customer, vehicle = self._create_customer_vehicle(session, request_data)
            service_request = ServiceRequest(
                public_reference=secrets.token_urlsafe(18),
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                issue_description=request_data["issue_description"],
                preferred_date=request_data["requested_start_at"],
                estimated_price_minor=service.estimated_price_minor,
                estimate_is_sample=service.is_sample,
                status="PENDING_REVIEW",
            )
            session.add(service_request)
            session.flush()

            now = datetime.now(timezone.utc)
            slot_statement = (
                select(AppointmentSlot)
                .where(
                    AppointmentSlot.is_enabled.is_(True),
                    AppointmentSlot.starts_at > now,
                    or_(
                        AppointmentSlot.service_id.is_(None),
                        AppointmentSlot.service_id == service.id,
                    ),
                    or_(
                        AppointmentSlot.vehicle_category.is_(None),
                        AppointmentSlot.vehicle_category == service.vehicle_category,
                    ),
                    AppointmentSlot.starts_at >= request_data["requested_start_at"],
                )
                .order_by(AppointmentSlot.starts_at)
                .limit(1)
            )
            requested_end = request_data.get("requested_end_at")
            if requested_end is not None:
                slot_statement = slot_statement.where(
                    AppointmentSlot.starts_at <= requested_end
                )
            occupied = (
                select(Booking.id)
                .where(
                    Booking.slot_id == AppointmentSlot.id,
                    Booking.status.in_(
                        ("CONFIRMED", "RESCHEDULE_PENDING", "IN_PROGRESS", "COMPLETED")
                    ),
                )
                .exists()
            )
            slot_statement = slot_statement.where(~occupied)
            slot = session.scalar(slot_statement)

            proposal_id = uuid.uuid4()
            proposal_status = (
                "PENDING_OWNER_APPROVAL" if slot is not None else "AWAITING_AVAILABILITY"
            )
            proposal = BookingProposal(
                id=proposal_id,
                public_reference=secrets.token_urlsafe(18),
                service_request_id=service_request.id,
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                service_id=service.id,
                requested_start_at=request_data["requested_start_at"],
                requested_end_at=requested_end,
                proposed_slot_id=slot.id if slot else None,
                priority_category=priority_category,
                priority_reason=priority_reason,
                assessment_source="RULES",
                graph_thread_id=graph_thread_id or f"booking-proposal:{proposal_id}",
                status=proposal_status,
            )
            session.add(proposal)
            session.flush()
            session.add_all(
                (
                    StatusHistory(
                        entity_type="SERVICE_REQUEST",
                        service_request_id=service_request.id,
                        new_status="PENDING_REVIEW",
                        actor_type="CUSTOMER",
                    ),
                    StatusHistory(
                        entity_type="BOOKING_PROPOSAL",
                        booking_proposal_id=proposal.id,
                        new_status=proposal_status,
                        actor_type="CUSTOMER",
                    ),
                )
            )
            result = {
                "booking_proposal_id": proposal.id,
                "booking_reference": proposal.public_reference,
                "service_request_reference": service_request.public_reference,
                "status": proposal.status,
                "proposed_slot_starts_at": slot.starts_at if slot else None,
                "is_sample_slot": slot.is_sample if slot else None,
                "is_sample_estimate": service.is_sample,
            }
        return result

    def submit_complaint(self, request_data: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            customer, vehicle = self._create_customer_vehicle(session, request_data)
            complaint = Complaint(
                public_reference=secrets.token_urlsafe(18),
                customer_id=customer.id,
                vehicle_id=vehicle.id,
                category=request_data["category"],
                severity="NORMAL",
                description=request_data["description"],
                status="OPEN",
            )
            session.add(complaint)
            session.flush()
            session.add(
                StatusHistory(
                    entity_type="COMPLAINT",
                    complaint_id=complaint.id,
                    new_status="OPEN",
                    actor_type="CUSTOMER",
                )
            )
            result = {
                "complaint_id": complaint.id,
                "reference": complaint.public_reference,
                "status": complaint.status,
            }
        return result

    @staticmethod
    def _find_active_service(
        session: Session,
        service_code: str,
        vehicle_category: str | None = None,
    ) -> Service:
        service = session.scalar(
            select(Service).where(
                Service.service_code == service_code,
                Service.is_active.is_(True),
            )
        )
        if service is None:
            raise RecordNotFoundError("The configured service was not found.")
        if vehicle_category is not None and service.vehicle_category != vehicle_category:
            raise InvalidInputError(
                "The configured service does not match the selected vehicle category."
            )
        return service

    @staticmethod
    def _create_customer_vehicle(
        session: Session,
        request_data: dict[str, Any],
    ) -> tuple[Customer, CustomerVehicle]:
        customer = Customer(
            name=request_data["customer_name"],
            contact_number=request_data["contact_number"],
            contact_email=request_data.get("contact_email"),
        )
        session.add(customer)
        session.flush()
        vehicle = CustomerVehicle(
            customer_id=customer.id,
            vehicle_category=request_data["vehicle_category"],
            fuel_type=request_data.get("fuel_type"),
            make=request_data["make"],
            model=request_data["model"],
        )
        session.add(vehicle)
        session.flush()
        return customer, vehicle

    def list_enquiries(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    Enquiry,
                    Customer.name,
                    Customer.contact_number,
                    Customer.contact_email,
                    CustomerVehicle.make,
                    CustomerVehicle.model,
                    Service.service_code,
                    Service.name,
                    ServiceRequest.id,
                    ServiceRequest.public_reference,
                    ServiceRequest.status,
                )
                .join(Customer, Enquiry.customer_id == Customer.id)
                .join(CustomerVehicle, Enquiry.vehicle_id == CustomerVehicle.id)
                .outerjoin(Service, Enquiry.service_id == Service.id)
                .outerjoin(ServiceRequest, ServiceRequest.enquiry_id == Enquiry.id)
                .order_by(Enquiry.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": enquiry.id,
                    "reference": enquiry.public_reference,
                    "status": enquiry.status,
                    "issue_description": enquiry.issue_description,
                    "created_at": enquiry.created_at,
                    "customer_name": customer_name,
                    "contact_number": contact_number,
                    "contact_email": contact_email,
                    "vehicle_make": make,
                    "vehicle_model": model,
                    "service_code": service_code,
                    "service_name": service_name,
                    "service_request_id": request_id,
                    "service_request_reference": request_reference,
                    "service_request_status": request_status,
                }
                for (
                    enquiry,
                    customer_name,
                    contact_number,
                    contact_email,
                    make,
                    model,
                    service_code,
                    service_name,
                    request_id,
                    request_reference,
                    request_status,
                ) in rows
            ]

    def set_enquiry_service_decision(
        self,
        enquiry_id: uuid.UUID,
        decision: str,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> str:
        with self._session_factory() as session:
            request_id = session.scalar(
                select(ServiceRequest.id).where(ServiceRequest.enquiry_id == enquiry_id)
            )
        if request_id is None:
            raise RecordNotFoundError("Enquiry service request was not found.")
        return self.set_service_request_decision(
            request_id, decision, owner_account_id, reason
        )

    def list_service_requests(
        self,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    ServiceRequest,
                    Customer.name,
                    Customer.contact_number,
                    Customer.contact_email,
                    CustomerVehicle.make,
                    CustomerVehicle.model,
                    Service.service_code,
                    Service.name,
                )
                .join(Customer, ServiceRequest.customer_id == Customer.id)
                .join(CustomerVehicle, ServiceRequest.vehicle_id == CustomerVehicle.id)
                .join(Service, ServiceRequest.service_id == Service.id)
                .order_by(ServiceRequest.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": request.id,
                    "reference": request.public_reference,
                    "status": request.status,
                    "issue_description": request.issue_description,
                    "preferred_date": request.preferred_date,
                    "estimated_price_minor": request.estimated_price_minor,
                    "estimate_is_sample": request.estimate_is_sample,
                    "created_at": request.created_at,
                    "customer_name": customer_name,
                    "contact_number": contact_number,
                    "contact_email": contact_email,
                    "vehicle_make": make,
                    "vehicle_model": model,
                    "service_code": service_code,
                    "service_name": service_name,
                }
                for (
                    request,
                    customer_name,
                    contact_number,
                    contact_email,
                    make,
                    model,
                    service_code,
                    service_name,
                ) in rows
            ]

    def list_booking_proposals(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    BookingProposal,
                    Customer.name,
                    Customer.contact_number,
                    CustomerVehicle.make,
                    CustomerVehicle.model,
                    Service.service_code,
                    Service.name,
                    AppointmentSlot.starts_at,
                    AppointmentSlot.is_sample,
                )
                .join(Customer, BookingProposal.customer_id == Customer.id)
                .join(CustomerVehicle, BookingProposal.vehicle_id == CustomerVehicle.id)
                .join(Service, BookingProposal.service_id == Service.id)
                .outerjoin(
                    AppointmentSlot,
                    BookingProposal.proposed_slot_id == AppointmentSlot.id,
                )
                .order_by(BookingProposal.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": proposal.id,
                    "reference": proposal.public_reference,
                    "status": proposal.status,
                    "requested_start_at": proposal.requested_start_at,
                    "requested_end_at": proposal.requested_end_at,
                    "priority_category": proposal.priority_category,
                    "priority_reason": proposal.priority_reason,
                    "assessment_at": proposal.assessment_at,
                    "assessment_source": proposal.assessment_source,
                    "proposed_slot_starts_at": slot_start,
                    "is_sample_slot": is_sample_slot,
                    "customer_name": customer_name,
                    "contact_number": contact_number,
                    "vehicle_make": make,
                    "vehicle_model": model,
                    "service_code": service_code,
                    "service_name": service_name,
                    "created_at": proposal.created_at,
                }
                for (
                    proposal,
                    customer_name,
                    contact_number,
                    make,
                    model,
                    service_code,
                    service_name,
                    slot_start,
                    is_sample_slot,
                ) in rows
            ]

    def list_bookings(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    Booking,
                    Customer.name,
                    Customer.contact_number,
                    CustomerVehicle.make,
                    CustomerVehicle.model,
                    Service.service_code,
                    Service.name,
                    AppointmentSlot.starts_at,
                    AppointmentSlot.ends_at,
                )
                .join(Customer, Booking.customer_id == Customer.id)
                .join(CustomerVehicle, Booking.vehicle_id == CustomerVehicle.id)
                .join(Service, Booking.service_id == Service.id)
                .join(AppointmentSlot, Booking.slot_id == AppointmentSlot.id)
                .order_by(AppointmentSlot.starts_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": booking.id,
                    "reference": booking.public_reference,
                    "status": booking.status,
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "confirmed_at": booking.confirmed_at,
                    "customer_name": customer_name,
                    "contact_number": contact_number,
                    "vehicle_make": make,
                    "vehicle_model": model,
                    "service_code": service_code,
                    "service_name": service_name,
                }
                for (
                    booking,
                    customer_name,
                    contact_number,
                    make,
                    model,
                    service_code,
                    service_name,
                    starts_at,
                    ends_at,
                ) in rows
            ]

    def set_booking_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> str:
        transitions = {
            "CONFIRMED": {"IN_PROGRESS", "CANCELLED"},
            "RESCHEDULE_PENDING": {"CANCELLED"},
            "IN_PROGRESS": {"COMPLETED"},
        }
        with self._session_factory.begin() as session:
            booking = session.scalar(
                select(Booking).where(Booking.id == booking_id).with_for_update()
            )
            if booking is None:
                raise RecordNotFoundError("Booking was not found.")
            owner = session.get(OwnerAccount, owner_account_id)
            if owner is None or not owner.is_authorized:
                raise InvalidTransitionError("An authorized owner is required.")
            if new_status not in transitions.get(booking.status, set()):
                raise InvalidTransitionError(
                    f"Booking cannot transition from {booking.status} to {new_status}."
                )
            old_status = booking.status
            booking.status = new_status
            booking.updated_at = datetime.now(timezone.utc)
            session.add(
                StatusHistory(
                    entity_type="BOOKING",
                    booking_id=booking.id,
                    old_status=old_status,
                    new_status=new_status,
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=f"booking:{booking.id}:{new_status.lower()}",
                    reason=reason,
                )
            )
        return new_status

    def reschedule_booking(
        self,
        booking_id: uuid.UUID,
        new_slot_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        with self._session_factory.begin() as session:
            booking = session.scalar(
                select(Booking).where(Booking.id == booking_id).with_for_update()
            )
            if booking is None:
                raise RecordNotFoundError("Booking was not found.")
            owner = self._require_authorized_owner(session, owner_account_id)
            if booking.status not in {"CONFIRMED", "RESCHEDULE_PENDING"}:
                raise InvalidTransitionError(
                    "Only confirmed or reschedule-pending bookings may be rescheduled."
                )
            slot = session.scalar(
                select(AppointmentSlot)
                .where(AppointmentSlot.id == new_slot_id)
                .with_for_update()
            )
            if (
                slot is None
                or not slot.is_enabled
                or slot.starts_at <= now
                or (
                    slot.service_id is not None
                    and slot.service_id != booking.service_id
                )
            ):
                raise SlotUnavailableError("The selected appointment slot is unavailable.")
            service = session.get(Service, booking.service_id)
            if (
                service is None
                or (
                    slot.vehicle_category is not None
                    and slot.vehicle_category != service.vehicle_category
                )
            ):
                raise SlotUnavailableError("The selected appointment slot is incompatible.")
            active_booking = session.scalar(
                select(Booking.id).where(
                    Booking.slot_id == slot.id,
                    Booking.id != booking.id,
                    Booking.status.in_(
                        ("CONFIRMED", "RESCHEDULE_PENDING", "IN_PROGRESS", "COMPLETED")
                    ),
                )
            )
            if active_booking is not None:
                raise SlotUnavailableError("The selected appointment slot is already reserved.")
            if booking.slot_id == slot.id and booking.status == "CONFIRMED":
                return {
                    "booking_id": booking.id,
                    "status": booking.status,
                    "slot_id": booking.slot_id,
                    "starts_at": slot.starts_at,
                    "ends_at": slot.ends_at,
                }

            old_status = booking.status
            old_slot_id = booking.slot_id
            booking.slot_id = slot.id
            booking.status = "CONFIRMED"
            booking.updated_at = now
            session.add(
                StatusHistory(
                    entity_type="BOOKING",
                    booking_id=booking.id,
                    old_status=old_status,
                    new_status="CONFIRMED",
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=(
                        f"booking:{booking.id}:rescheduled:{old_slot_id}:{slot.id}"
                    ),
                    reason=reason or f"Rescheduled to configured slot {slot.slot_code}.",
                )
            )
            return {
                "booking_id": booking.id,
                "status": booking.status,
                "slot_id": slot.id,
                "starts_at": slot.starts_at,
                "ends_at": slot.ends_at,
            }

    def list_complaints(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    Complaint,
                    Customer.name,
                    Customer.contact_number,
                    CustomerVehicle.make,
                    CustomerVehicle.model,
                )
                .join(Customer, Complaint.customer_id == Customer.id)
                .join(CustomerVehicle, Complaint.vehicle_id == CustomerVehicle.id)
                .order_by(Complaint.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": complaint.id,
                    "reference": complaint.public_reference,
                    "status": complaint.status,
                    "category": complaint.category,
                    "severity": complaint.severity,
                    "description": complaint.description,
                    "created_at": complaint.created_at,
                    "customer_name": customer_name,
                    "contact_number": contact_number,
                    "vehicle_make": make,
                    "vehicle_model": model,
                }
                for complaint, customer_name, contact_number, make, model in rows
            ]

    def set_complaint_status(
        self,
        complaint_id: uuid.UUID,
        new_status: str,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> str:
        transitions = {
            "OPEN": {"UNDER_REVIEW", "ESCALATED", "CLOSED"},
            "UNDER_REVIEW": {"ESCALATED", "RESOLVED", "CLOSED"},
            "ESCALATED": {"UNDER_REVIEW", "RESOLVED", "CLOSED"},
            "RESOLVED": {"CLOSED"},
        }
        with self._session_factory.begin() as session:
            complaint = session.scalar(
                select(Complaint).where(Complaint.id == complaint_id).with_for_update()
            )
            if complaint is None:
                raise RecordNotFoundError("Complaint was not found.")
            owner = session.get(OwnerAccount, owner_account_id)
            if owner is None or not owner.is_authorized:
                raise InvalidTransitionError("An authorized owner is required.")
            if new_status not in transitions.get(complaint.status, set()):
                raise InvalidTransitionError(
                    f"Complaint cannot transition from {complaint.status} to {new_status}."
                )
            old_status = complaint.status
            complaint.status = new_status
            complaint.updated_at = datetime.now(timezone.utc)
            session.add(
                StatusHistory(
                    entity_type="COMPLAINT",
                    complaint_id=complaint.id,
                    old_status=old_status,
                    new_status=new_status,
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=f"complaint:{complaint.id}:{new_status.lower()}",
                    reason=reason,
                )
            )
        return new_status

    def list_agent_activity(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            activities = session.scalars(
                select(AgentActivity)
                .order_by(AgentActivity.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "id": item.id,
                    "agent_name": item.agent_name,
                    "intent": item.intent,
                    "execution_status": item.execution_status,
                    "duration_ms": item.duration_ms,
                    "created_at": item.created_at,
                }
                for item in activities
            ]

    def record_agent_activity(
        self,
        *,
        conversation_id: str,
        agent_name: str,
        intent: str | None,
        execution_status: str,
        duration_ms: int | None = None,
    ) -> uuid.UUID:
        try:
            uuid.UUID(conversation_id)
        except (AttributeError, ValueError) as exc:
            raise InvalidInputError("A UUID conversation ID is required.") from exc

        if agent_name not in {
            "supervisor",
            "faq",
            "service",
            "enquiry",
            "booking",
            "complaint",
        }:
            raise InvalidInputError("The agent name is not supported.")
        if intent is not None and intent not in {
            "faq",
            "service",
            "enquiry",
            "booking",
            "complaint",
        }:
            raise InvalidInputError("The agent intent is not supported.")
        if execution_status not in {"STARTED", "COMPLETED", "NEEDS_INPUT", "FAILED"}:
            raise InvalidInputError("The agent execution status is not supported.")
        if duration_ms is not None and duration_ms < 0:
            raise InvalidInputError("Activity duration cannot be negative.")

        activity_id = uuid.uuid4()
        with self._session_factory.begin() as session:
            session.add(
                AgentActivity(
                    id=activity_id,
                    conversation_id=conversation_id,
                    agent_name=agent_name,
                    intent=intent,
                    execution_status=execution_status,
                    duration_ms=duration_ms,
                    sanitized_summary=None,
                    metadata_json={},
                )
            )
        return activity_id

    def get_public_enquiry_status(self, reference: str) -> dict[str, str | None] | None:
        with self._session_factory() as session:
            row = session.execute(
                select(Enquiry, ServiceRequest.status)
                .outerjoin(ServiceRequest, ServiceRequest.enquiry_id == Enquiry.id)
                .where(Enquiry.public_reference == reference)
            ).first()
            if row is None:
                return None
            enquiry, service_request_status = row
            return {
                "enquiry_status": enquiry.status,
                "service_request_status": service_request_status,
            }

    def get_public_complaint_status(self, reference: str) -> dict[str, str] | None:
        with self._session_factory() as session:
            complaint = session.scalar(
                select(Complaint).where(Complaint.public_reference == reference)
            )
            if complaint is None:
                return None
            return {"complaint_status": complaint.status}

    def dashboard_counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return {
                "pending_enquiries": session.scalar(
                    select(func.count()).select_from(Enquiry).where(Enquiry.status == "SUBMITTED")
                )
                or 0,
                "pending_service_requests": session.scalar(
                    select(func.count())
                    .select_from(ServiceRequest)
                    .where(ServiceRequest.status == "PENDING_REVIEW")
                )
                or 0,
                "pending_booking_proposals": session.scalar(
                    select(func.count())
                    .select_from(BookingProposal)
                    .where(BookingProposal.status == "PENDING_OWNER_APPROVAL")
                )
                or 0,
                "open_complaints": session.scalar(
                    select(func.count())
                    .select_from(Complaint)
                    .where(Complaint.status.in_(("OPEN", "UNDER_REVIEW", "ESCALATED")))
                )
                or 0,
            }

    def update_service(
        self,
        service_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            self._require_authorized_owner(session, owner_account_id)
            service = session.scalar(
                select(Service).where(Service.id == service_id).with_for_update()
            )
            if service is None:
                raise RecordNotFoundError("Service was not found.")
            for key, value in changes.items():
                setattr(service, key, value)
            if "estimated_price_minor" in changes:
                service.configuration_source = "BUSINESS"
                service.is_sample = False
            if changes:
                service.updated_at = datetime.now(timezone.utc)
            return {
                "id": service.id,
                "service_code": service.service_code,
                "name": service.name,
                "vehicle_category": service.vehicle_category,
                "description": service.description,
                "estimated_price_minor": service.estimated_price_minor,
                "currency": service.currency,
                "is_sample": service.is_sample,
                "configuration_source": service.configuration_source,
                "is_active": service.is_active,
            }

    def create_service(
        self,
        owner_account_id: uuid.UUID,
        service_data: dict[str, Any],
    ) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            self._require_authorized_owner(session, owner_account_id)
            service = Service(
                **service_data,
                configuration_source="BUSINESS",
                is_sample=False,
                is_active=True,
            )
            session.add(service)
            session.flush()
            return {
                "id": service.id,
                "service_code": service.service_code,
                "name": service.name,
                "vehicle_category": service.vehicle_category,
                "description": service.description,
                "estimated_price_minor": service.estimated_price_minor,
                "currency": service.currency,
                "is_sample": service.is_sample,
                "configuration_source": service.configuration_source,
                "is_active": service.is_active,
            }

    def seed_sample_configuration(
        self,
        service_rows: list[dict[str, Any]],
        slot_rows: list[dict[str, Any]],
    ) -> tuple[int, int]:
        added_services = 0
        added_slots = 0
        with self._session_factory.begin() as session:
            for row in service_rows:
                exists = session.scalar(
                    select(Service.id).where(Service.service_code == row["service_code"])
                )
                if exists is None:
                    session.add(
                        Service(
                            service_code=row["service_code"],
                            name=row["name"],
                            vehicle_category=row["vehicle_category"],
                            description=row["description"],
                            estimated_price_minor=row["estimated_price_minor"],
                            currency=row.get("currency", "INR"),
                            configuration_source="SAMPLE",
                            is_sample=True,
                            is_active=row.get("is_active", True),
                        )
                    )
                    added_services += 1
            session.flush()
            for row in slot_rows:
                exists = session.scalar(
                    select(AppointmentSlot.id).where(
                        AppointmentSlot.slot_code == row["slot_code"]
                    )
                )
                if exists is None:
                    session.add(
                        AppointmentSlot(
                            slot_code=row["slot_code"],
                            service_id=None,
                            vehicle_category=row.get("vehicle_category"),
                            starts_at=row["starts_at"],
                            ends_at=row["ends_at"],
                            is_enabled=row.get("is_enabled", True),
                            configuration_source="SAMPLE",
                            is_sample=True,
                        )
                    )
                    added_slots += 1
        return added_services, added_slots

    def create_slot(
        self,
        owner_account_id: uuid.UUID,
        slot_data: dict[str, Any],
    ) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            self._require_authorized_owner(session, owner_account_id)
            service_id = None
            vehicle_category = slot_data.get("vehicle_category")
            service_code = slot_data.get("service_code")
            if service_code is not None:
                service = self._find_active_service(session, service_code)
                service_id = service.id
                if vehicle_category is not None and vehicle_category != service.vehicle_category:
                    raise InvalidTransitionError(
                        "Slot vehicle category must match its configured service."
                    )
                vehicle_category = service.vehicle_category
            elif vehicle_category is None:
                raise InvalidTransitionError(
                    "A slot must be associated with a service or vehicle category."
                )
            slot = AppointmentSlot(
                slot_code=slot_data["slot_code"],
                service_id=service_id,
                vehicle_category=vehicle_category,
                starts_at=slot_data["starts_at"],
                ends_at=slot_data["ends_at"],
                is_enabled=True,
                configuration_source="BUSINESS",
                is_sample=False,
            )
            session.add(slot)
            session.flush()
            return {
                "id": slot.id,
                "slot_code": slot.slot_code,
                "starts_at": slot.starts_at,
                "ends_at": slot.ends_at,
                "is_enabled": slot.is_enabled,
                "is_sample": slot.is_sample,
            }

    def set_slot_enabled(
        self,
        slot_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        enabled: bool,
    ) -> dict[str, Any]:
        with self._session_factory.begin() as session:
            self._require_authorized_owner(session, owner_account_id)
            slot = session.scalar(
                select(AppointmentSlot).where(AppointmentSlot.id == slot_id).with_for_update()
            )
            if slot is None:
                raise RecordNotFoundError("Appointment slot was not found.")
            if not enabled:
                active_booking = session.scalar(
                    select(Booking.id).where(
                        Booking.slot_id == slot.id,
                        Booking.status.in_(
                            ("CONFIRMED", "RESCHEDULE_PENDING", "IN_PROGRESS", "COMPLETED")
                        ),
                    )
                )
                if active_booking is not None:
                    raise InvalidTransitionError(
                        "A slot with an active booking cannot be disabled."
                    )
            slot.is_enabled = enabled
            return {
                "id": slot.id,
                "slot_code": slot.slot_code,
                "is_enabled": slot.is_enabled,
            }

    @staticmethod
    def _require_authorized_owner(session: Session, owner_account_id: uuid.UUID) -> OwnerAccount:
        owner = session.get(OwnerAccount, owner_account_id)
        if owner is None or not owner.is_authorized:
            raise InvalidTransitionError("An authorized owner is required.")
        return owner

    def get_owner_credentials(self, email: str) -> OwnerCredentials | None:
        with self._session_factory() as session:
            owner = session.scalar(select(OwnerAccount).where(OwnerAccount.email == email.lower()))
            if owner is None:
                return None
            return OwnerCredentials(
                owner_id=owner.id,
                email=owner.email,
                password_hash=owner.password_hash,
                is_authorized=owner.is_authorized,
            )

    def provision_owner_account(self, email: str, password_hash: str) -> uuid.UUID:
        with self._session_factory.begin() as session:
            existing = session.scalar(
                select(OwnerAccount.id).where(OwnerAccount.is_authorized.is_(True)).limit(1)
            )
            if existing is not None:
                raise InvalidTransitionError("An authorized owner account already exists.")
            owner = OwnerAccount(
                email=email.lower(),
                password_hash=password_hash,
                is_authorized=True,
            )
            session.add(owner)
            session.flush()
            return owner.id

    def update_owner_login(self, owner_id: uuid.UUID) -> None:
        with self._session_factory.begin() as session:
            owner = session.get(OwnerAccount, owner_id)
            if owner is not None and owner.is_authorized:
                owner.last_login_at = datetime.now(timezone.utc)

    def create_owner_session(
        self,
        owner_id: uuid.UUID,
        token_hash: str,
        csrf_token_hash: str,
        expires_at: datetime,
    ) -> uuid.UUID:
        with self._session_factory.begin() as session:
            self._require_authorized_owner(session, owner_id)
            owner_session = OwnerSession(
                owner_id=owner_id,
                token_hash=token_hash,
                csrf_token_hash=csrf_token_hash,
                expires_at=expires_at,
            )
            session.add(owner_session)
            session.flush()
            return owner_session.id

    def get_owner_session(self, token_hash: str) -> OwnerSessionRecord | None:
        now = datetime.now(timezone.utc)
        with self._session_factory.begin() as session:
            row = session.execute(
                select(OwnerSession, OwnerAccount)
                .join(OwnerAccount, OwnerSession.owner_id == OwnerAccount.id)
                .where(
                    OwnerSession.token_hash == token_hash,
                    OwnerSession.revoked_at.is_(None),
                    OwnerSession.expires_at > now,
                    OwnerAccount.is_authorized.is_(True),
                )
            ).first()
            if row is None:
                return None
            owner_session, owner = row
            owner_session.last_seen_at = now
            return OwnerSessionRecord(
                session_id=owner_session.id,
                owner_id=owner.id,
                email=owner.email,
                csrf_token_hash=owner_session.csrf_token_hash,
                expires_at=owner_session.expires_at,
            )

    def revoke_owner_session(self, token_hash: str) -> bool:
        now = datetime.now(timezone.utc)
        with self._session_factory.begin() as session:
            owner_session = session.scalar(
                select(OwnerSession)
                .where(
                    OwnerSession.token_hash == token_hash,
                    OwnerSession.revoked_at.is_(None),
                )
                .with_for_update()
            )
            if owner_session is None:
                return False
            owner_session.revoked_at = now
            return True

    def get_outbox_status(self, event_id: uuid.UUID) -> str:
        with self._session_factory() as session:
            event = session.get(OutboxEvent, event_id)
            if event is None:
                raise RecordNotFoundError("Outbox event was not found.")
            return event.status

    def get_booking_proposal_workflow(
        self,
        proposal_id: uuid.UUID,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            row = session.execute(
                select(BookingProposal, Booking.id)
                .outerjoin(Booking, Booking.proposal_id == BookingProposal.id)
                .where(BookingProposal.id == proposal_id)
            ).first()
            if row is None:
                raise RecordNotFoundError("Booking proposal was not found.")
            proposal, booking_id = row
            return {
                "proposal_id": proposal.id,
                "proposal_reference": proposal.public_reference,
                "status": proposal.status,
                "graph_thread_id": proposal.graph_thread_id,
                "booking_id": booking_id,
            }

    def set_service_request_decision(
        self,
        request_id: uuid.UUID,
        decision: str,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> str:
        if decision not in {"ACCEPTED", "REJECTED"}:
            raise InvalidTransitionError("Service requests may only be accepted or rejected here.")

        with self._session_factory.begin() as session:
            request = session.scalar(
                select(ServiceRequest).where(ServiceRequest.id == request_id).with_for_update()
            )
            if request is None:
                raise RecordNotFoundError("Service request was not found.")
            owner = session.get(OwnerAccount, owner_account_id)
            if owner is None or not owner.is_authorized:
                raise InvalidTransitionError("An authorized owner is required.")
            if request.status == decision:
                return request.status
            if request.status != "PENDING_REVIEW":
                raise InvalidTransitionError("Service request is no longer pending review.")

            old_status = request.status
            request.status = decision
            request.version += 1
            request.updated_at = datetime.now(timezone.utc)
            session.add(
                StatusHistory(
                    entity_type="SERVICE_REQUEST",
                    service_request_id=request.id,
                    old_status=old_status,
                    new_status=decision,
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=f"service-request:{request.id}:{decision}",
                    reason=reason,
                )
            )
            if request.enquiry_id is not None:
                enquiry = session.get(Enquiry, request.enquiry_id)
                if enquiry is not None and enquiry.status == "SUBMITTED":
                    old_enquiry_status = enquiry.status
                    enquiry.status = "CONVERTED" if decision == "ACCEPTED" else "CLOSED"
                    enquiry.updated_at = datetime.now(timezone.utc)
                    session.add(
                        StatusHistory(
                            entity_type="ENQUIRY",
                            enquiry_id=enquiry.id,
                            old_status=old_enquiry_status,
                            new_status=enquiry.status,
                            actor_type="OWNER",
                            owner_account_id=owner.id,
                            idempotency_key=f"enquiry:{enquiry.id}:{enquiry.status.lower()}",
                            reason=reason,
                        )
                    )
            self._add_outbox_event(
                session,
                event_type="service_request.status_changed",
                aggregate_type="SERVICE_REQUEST",
                aggregate_id=request.id,
                idempotency_key=f"service-request:{request.id}:{decision}",
                payload={"service_request_id": str(request.id), "status": decision},
            )
        return decision

    def update_service_request_progress(
        self,
        request_id: uuid.UUID,
        new_status: str,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> str:
        transitions = {
            "ACCEPTED": {"IN_PROGRESS", "CANCELLED"},
            "IN_PROGRESS": {"COMPLETED", "CANCELLED"},
        }
        with self._session_factory.begin() as session:
            request = session.scalar(
                select(ServiceRequest).where(ServiceRequest.id == request_id).with_for_update()
            )
            if request is None:
                raise RecordNotFoundError("Service request was not found.")
            owner = self._require_authorized_owner(session, owner_account_id)
            if new_status not in transitions.get(request.status, set()):
                raise InvalidTransitionError(
                    f"Service request cannot transition from {request.status} to {new_status}."
                )
            old_status = request.status
            request.status = new_status
            request.version += 1
            request.updated_at = datetime.now(timezone.utc)
            idempotency_key = f"service-request:{request.id}:{new_status.lower()}"
            session.add(
                StatusHistory(
                    entity_type="SERVICE_REQUEST",
                    service_request_id=request.id,
                    old_status=old_status,
                    new_status=new_status,
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=idempotency_key,
                    reason=reason,
                )
            )
            self._add_outbox_event(
                session,
                event_type="service_request.status_changed",
                aggregate_type="SERVICE_REQUEST",
                aggregate_id=request.id,
                idempotency_key=idempotency_key,
                payload={"service_request_id": str(request.id), "status": new_status},
            )
        return new_status

    def approve_booking_proposal(
        self,
        proposal_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> BookingApproval:
        return self._decide_booking_proposal(
            proposal_id=proposal_id,
            owner_account_id=owner_account_id,
            decision="APPROVED",
            reason=reason,
        )

    def reject_booking_proposal(
        self,
        proposal_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        reason: str | None = None,
    ) -> uuid.UUID:
        result = self._decide_booking_proposal(
            proposal_id=proposal_id,
            owner_account_id=owner_account_id,
            decision="REJECTED",
            reason=reason,
        )
        return result.outbox_event_id

    def _decide_booking_proposal(
        self,
        proposal_id: uuid.UUID,
        owner_account_id: uuid.UUID,
        decision: str,
        reason: str | None,
    ) -> BookingApproval:
        with self._session_factory.begin() as session:
            proposal = session.scalar(
                select(BookingProposal)
                .where(BookingProposal.id == proposal_id)
                .with_for_update()
            )
            if proposal is None:
                raise RecordNotFoundError("Booking proposal was not found.")

            owner = session.get(OwnerAccount, owner_account_id)
            if owner is None or not owner.is_authorized:
                raise InvalidTransitionError("An authorized owner is required.")

            event_key = f"booking-proposal:{proposal.id}:{decision.lower()}"
            if proposal.status == decision:
                event = session.scalar(
                    select(OutboxEvent).where(OutboxEvent.idempotency_key == event_key)
                )
                if event is None:
                    raise RuntimeError("The recorded decision is missing its outbox event.")
                booking = session.scalar(
                    select(Booking).where(Booking.proposal_id == proposal.id)
                )
                if decision == "APPROVED" and booking is None:
                    raise RuntimeError("The approved proposal is missing its booking.")
                return BookingApproval(
                    booking_id=booking.id if booking else None,
                    outbox_event_id=event.id,
                )
            if proposal.status != "PENDING_OWNER_APPROVAL":
                raise InvalidTransitionError("Booking proposal is no longer pending approval.")

            if proposal.service_request_id is not None:
                service_request = session.scalar(
                    select(ServiceRequest)
                    .where(ServiceRequest.id == proposal.service_request_id)
                    .with_for_update()
                )
                if service_request is None or service_request.status != "ACCEPTED":
                    raise InvalidTransitionError(
                        "The linked service request must be accepted separately before booking approval."
                    )

            booking: Booking | None = None
            if decision == "APPROVED":
                if proposal.proposed_slot_id is None:
                    raise SlotUnavailableError("The proposal has no configured appointment slot.")

                slot = session.scalar(
                    select(AppointmentSlot)
                    .where(AppointmentSlot.id == proposal.proposed_slot_id)
                    .with_for_update()
                )
                now = datetime.now(timezone.utc)
                if slot is None or not slot.is_enabled or slot.starts_at <= now:
                    raise SlotUnavailableError("The proposed appointment slot is unavailable.")

                active_booking = session.scalar(
                    select(Booking.id).where(
                        Booking.slot_id == slot.id,
                        Booking.status.in_(
                            ("CONFIRMED", "RESCHEDULE_PENDING", "IN_PROGRESS", "COMPLETED")
                        ),
                    )
                )
                if active_booking is not None:
                    raise SlotUnavailableError("The proposed appointment slot is already reserved.")

                booking = Booking(
                    public_reference=uuid.uuid4().hex,
                    proposal_id=proposal.id,
                    slot_id=slot.id,
                    customer_id=proposal.customer_id,
                    vehicle_id=proposal.vehicle_id,
                    service_id=proposal.service_id,
                    status="CONFIRMED",
                    approved_by_owner_id=owner.id,
                )
                session.add(booking)
                session.flush()
                session.add(
                    StatusHistory(
                        entity_type="BOOKING",
                        booking_id=booking.id,
                        old_status=None,
                        new_status="CONFIRMED",
                        actor_type="OWNER",
                        owner_account_id=owner.id,
                        idempotency_key=f"booking:{booking.id}:confirmed",
                        reason=reason,
                    )
                )

            old_status = proposal.status
            proposal.status = decision
            proposal.decided_by_owner_id = owner.id
            proposal.decided_at = datetime.now(timezone.utc)
            proposal.decision_reason = reason
            proposal.version += 1
            proposal.updated_at = datetime.now(timezone.utc)
            session.add(
                StatusHistory(
                    entity_type="BOOKING_PROPOSAL",
                    booking_proposal_id=proposal.id,
                    old_status=old_status,
                    new_status=decision,
                    actor_type="OWNER",
                    owner_account_id=owner.id,
                    idempotency_key=f"booking-proposal:{proposal.id}:{decision.lower()}",
                    reason=reason,
                )
            )

            event = self._add_outbox_event(
                session,
                event_type="booking.proposal_decided",
                aggregate_type="BOOKING_PROPOSAL",
                aggregate_id=proposal.id,
                idempotency_key=event_key,
                payload={
                    "proposal_id": str(proposal.id),
                    "decision": decision,
                    "thread_id": proposal.graph_thread_id,
                    "booking_id": str(booking.id) if booking else None,
                },
            )
            session.flush()
            result = BookingApproval(
                booking_id=booking.id if booking else None,
                outbox_event_id=event.id,
            )

        return result

    @staticmethod
    def _add_outbox_event(
        session: Session,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: uuid.UUID,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> OutboxEvent:
        event = session.scalar(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == idempotency_key)
        )
        if event is not None:
            return event
        event = OutboxEvent(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        session.add(event)
        session.flush()
        return event

    def claim_outbox_events(
        self,
        worker_id: str,
        limit: int = 20,
        lease_seconds: int = 60,
        event_types: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not worker_id.strip() or limit < 1 or lease_seconds < 1:
            raise ValueError("A worker ID, positive limit and positive lease are required.")
        if event_types is not None and not event_types:
            return []
        now = datetime.now(timezone.utc)
        with self._session_factory.begin() as session:
            eligible = or_(
                and_(
                    OutboxEvent.status == "PENDING",
                    OutboxEvent.available_at <= now,
                ),
                and_(
                    OutboxEvent.status == "PROCESSING",
                    OutboxEvent.lease_until <= now,
                ),
            )
            filters = [eligible]
            if event_types is not None:
                filters.append(OutboxEvent.event_type.in_(event_types))
            exhausted = session.scalars(
                select(OutboxEvent)
                .where(*filters, OutboxEvent.attempt_count >= MAX_OUTBOX_ATTEMPTS)
                .with_for_update(skip_locked=True)
            ).all()
            for event in exhausted:
                event.status = "DEAD"
                event.lease_owner = None
                event.lease_until = None
                event.last_error_code = "OUTBOX_RETRY_EXHAUSTED"

            events = session.scalars(
                select(OutboxEvent)
                .where(*filters, OutboxEvent.attempt_count < MAX_OUTBOX_ATTEMPTS)
                .order_by(OutboxEvent.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).all()
            claimed = []
            for event in events:
                event.status = "PROCESSING"
                event.lease_owner = worker_id
                event.lease_until = now + timedelta(seconds=lease_seconds)
                event.attempt_count += 1
                claimed.append(
                    {
                        "id": event.id,
                        "event_type": event.event_type,
                        "aggregate_type": event.aggregate_type,
                        "aggregate_id": event.aggregate_id,
                        "idempotency_key": event.idempotency_key,
                        "payload": event.payload,
                        "attempt_count": event.attempt_count,
                    }
                )
        return claimed

    def complete_outbox_event(self, event_id: uuid.UUID, worker_id: str) -> None:
        with self._session_factory.begin() as session:
            event = session.scalar(
                select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
            )
            if event is None:
                raise RecordNotFoundError("Outbox event was not found.")
            if event.status == "DELIVERED":
                return
            if event.status != "PROCESSING" or event.lease_owner != worker_id:
                raise InvalidTransitionError("The outbox event is not leased to this worker.")
            event.status = "DELIVERED"
            event.delivered_at = datetime.now(timezone.utc)
            event.lease_owner = None
            event.lease_until = None

    def renew_outbox_event_lease(
        self,
        event_id: uuid.UUID,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> bool:
        if not worker_id.strip() or lease_seconds < 1:
            raise ValueError("A worker ID and positive lease are required.")
        now = datetime.now(timezone.utc)
        with self._session_factory.begin() as session:
            event = session.scalar(
                select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
            )
            if (
                event is None
                or event.status != "PROCESSING"
                or event.lease_owner != worker_id
                or event.lease_until is None
                or event.lease_until <= now
            ):
                return False
            event.lease_until = now + timedelta(seconds=lease_seconds)
            return True

    def retry_outbox_event(
        self,
        event_id: uuid.UUID,
        worker_id: str,
        error_code: str,
    ) -> str:
        safe_error_code = (
            error_code if ERROR_CODE_PATTERN.fullmatch(error_code) else "WORKFLOW_RESUME_FAILED"
        )
        with self._session_factory.begin() as session:
            event = session.scalar(
                select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
            )
            if event is None:
                raise RecordNotFoundError("Outbox event was not found.")
            if event.status != "PROCESSING" or event.lease_owner != worker_id:
                raise InvalidTransitionError("The outbox event is not leased to this worker.")
            event.last_error_code = safe_error_code
            event.lease_owner = None
            event.lease_until = None
            if event.attempt_count >= MAX_OUTBOX_ATTEMPTS:
                event.status = "DEAD"
            else:
                event.status = "PENDING"
                delay_seconds = min(2 ** event.attempt_count, 3600)
                event.available_at = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
            return event.status
