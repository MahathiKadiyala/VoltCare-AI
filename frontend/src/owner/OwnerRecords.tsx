import { useCallback, useState, type FormEvent } from 'react'
import { CalendarClock, Check, CheckCircle2, RefreshCw, X } from 'lucide-react'
import {
  ownerApi,
  type BookingProposal,
  type Complaint,
  type Enquiry,
  type ServiceRequest,
} from '../api/owner'
import {
  ConfirmationDialog,
  type ConfirmationRequest,
  EmptyState,
  ErrorState,
  LoadingState,
} from '../components/OwnerFeedback'
import { formatDate } from './formatters'
import { runOwnerAction, useOwnerResource } from './useOwnerResource'
import {
  ContactDetails,
  Detail,
  OwnerRecordCard,
  SectionIntro,
} from './OwnerUi'

function ActionNotice({ children }: { children: string }) {
  return (
    <div className="owner-action-notice" role="status">
      <CheckCircle2 size={18} aria-hidden="true" />
      <span>{children}</span>
    </div>
  )
}

function createConfirmation(
  title: string,
  description: string,
  confirmLabel: string,
  action: (reason: string) => Promise<void>,
): ConfirmationRequest {
  return { title, description, confirmLabel, onConfirm: action }
}

export function EnquiriesSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.enquiries(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function decide(enquiry: Enquiry, status: 'ACCEPTED' | 'REJECTED') {
    setDialog(createConfirmation(
      `${status === 'ACCEPTED' ? 'Accept' : 'Reject'} the linked request for ${enquiry.reference}?`,
      'This records the linked service-request decision. It does not approve any booking proposal.',
      status === 'ACCEPTED' ? 'Accept linked request' : 'Reject linked request',
      async (reason) => {
        const result = await runOwnerAction(
          () => ownerApi.decideEnquiry(enquiry.id, status, reason),
          onUnauthorized,
        )
        setNotice(`Linked service request for ${enquiry.reference} marked ${result.status}.`)
        await refresh()
      },
    ))
  }

  return (
    <>
      <SectionIntro
        title="Customer enquiries"
        description="Review enquiry details and record a service decision separately from booking approval."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ActionNotice>{notice}</ActionNotice>}
      {isLoading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && data?.length === 0 && <EmptyState>No enquiries have been submitted.</EmptyState>}
      {!isLoading && !error && data?.map((item) => (
        <OwnerRecordCard key={item.id} title={item.customer_name} reference={item.reference} status={item.status}
          actions={item.status === 'SUBMITTED' ? (
            <>
              <button className="owner-button owner-button-primary" type="button" onClick={() => decide(item, 'ACCEPTED')}>
                <Check size={16} aria-hidden="true" />
                Accept service request
              </button>
              <button className="owner-button owner-button-danger" type="button" onClick={() => decide(item, 'REJECTED')}>
                <X size={16} aria-hidden="true" />
                Reject
              </button>
            </>
          ) : undefined}
        >
          <ContactDetails name={item.customer_name} phone={item.contact_number} email={item.contact_email} />
          <Detail label="Vehicle">{item.vehicle_make} {item.vehicle_model}</Detail>
          <Detail label="Service">{item.service_name ?? item.service_code}</Detail>
          <Detail label="Submitted">{formatDate(item.created_at)}</Detail>
          <Detail label="Linked request">
            {item.service_request_reference
              ? `${item.service_request_reference} · ${item.service_request_status ?? 'Status unavailable'}`
              : 'No service request'}
          </Detail>
          <p className="owner-description">{item.issue_description || 'No enquiry description provided.'}</p>
        </OwnerRecordCard>
      ))}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
      <ManualEnquiryForm onCreated={() => void load()} />
    </>
  )
}

function ManualEnquiryForm({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false)
  const [customerName, setCustomerName] = useState('')
  const [contactNumber, setContactNumber] = useState('')
  const [vehicleCategory, setVehicleCategory] = useState<'electric' | 'conventional'>('electric')
  const [make, setMake] = useState('')
  const [model, setModel] = useState('')
  const [fuelType, setFuelType] = useState<'petrol' | 'diesel'>('petrol')
  const [issueDescription, setIssueDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    if (!customerName.trim() || !/^\d{10}$/.test(contactNumber.trim()) || !make.trim() || !model.trim() || !issueDescription.trim()) {
      setFeedback({ kind: 'error', text: 'Enter name, 10-digit phone, vehicle make, model, and issue description.' })
      return
    }
    setBusy(true)
    setFeedback(null)
    try {
      const res = await ownerApi.createEnquiry({
        customer_name: customerName.trim(),
        contact_number: contactNumber.trim(),
        vehicle_category: vehicleCategory,
        make: make.trim(),
        model: model.trim(),
        ...(vehicleCategory === 'conventional' ? { fuel_type: fuelType } : {}),
        issue_description: issueDescription.trim(),
      })
      setFeedback({ kind: 'success', text: `Enquiry ${res.reference} created.` })
      setCustomerName('')
      setContactNumber('')
      setMake('')
      setModel('')
      setIssueDescription('')
      setOpen(false)
      onCreated()
    } catch (err) {
      setFeedback({ kind: 'error', text: err instanceof Error ? err.message : 'Unable to create enquiry.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="owner-manual-create">
      <button type="button" className="owner-btn-secondary" onClick={() => setOpen((v) => !v)}>
        {open ? 'Hide new enquiry form' : '+ New enquiry'}
      </button>
      {feedback && (
        <p className={`owner-form-feedback owner-form-feedback-${feedback.kind}`} role="status">
          {feedback.text}
        </p>
      )}
      {open && (
        <form className="owner-manual-form" onSubmit={handleSubmit}>
          <input value={customerName} onChange={(e) => setCustomerName(e.target.value)} placeholder="Customer name" aria-label="Customer name" required />
          <input value={contactNumber} onChange={(e) => setContactNumber(e.target.value)} placeholder="10-digit phone" aria-label="10-digit phone" required />
          <select value={vehicleCategory} onChange={(e) => setVehicleCategory(e.target.value as 'electric' | 'conventional')} aria-label="Vehicle category">
            <option value="electric">Electric</option>
            <option value="conventional">Conventional</option>
          </select>
          {vehicleCategory === 'conventional' && (
            <select value={fuelType} onChange={(e) => setFuelType(e.target.value as 'petrol' | 'diesel')} aria-label="Fuel type">
              <option value="petrol">Petrol</option>
              <option value="diesel">Diesel</option>
            </select>
          )}
          <input value={make} onChange={(e) => setMake(e.target.value)} placeholder="Vehicle make" aria-label="Vehicle make" required />
          <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="Vehicle model" aria-label="Vehicle model" required />
          <textarea value={issueDescription} onChange={(e) => setIssueDescription(e.target.value)} placeholder="Issue description" aria-label="Issue description" required />
          <button type="submit" className="owner-btn-primary" disabled={busy}>
            {busy ? 'Saving...' : 'Save enquiry'}
          </button>
        </form>
      )}
    </div>
  )
}

const requestTransitions: Record<string, Array<'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED'>> = {
  ACCEPTED: ['IN_PROGRESS', 'CANCELLED'],
  IN_PROGRESS: ['COMPLETED', 'CANCELLED'],
}

export function ServiceRequestsSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.serviceRequests(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function update(item: ServiceRequest, status: 'ACCEPTED' | 'REJECTED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED') {
    const description = status === 'ACCEPTED' || status === 'REJECTED'
      ? 'This changes service acceptance only. Booking proposals still require a separate owner decision.'
      : `Record the service request as ${status.replaceAll('_', ' ').toLowerCase()}.`
    setDialog(createConfirmation(
      `${status.replaceAll('_', ' ')} service request ${item.reference}?`,
      description,
      `Confirm ${status.replaceAll('_', ' ').toLowerCase()}`,
      async (reason) => {
        await runOwnerAction(
          () => ownerApi.updateServiceRequest(item.id, status, reason),
          onUnauthorized,
        )
        setNotice(`Service request ${item.reference} marked ${status.toLowerCase()}.`)
        await refresh()
      },
    ))
  }

  return (
    <>
      <SectionIntro
        title="Service requests"
        description="Accept or reject new work, then track its service progress. These decisions do not confirm appointments."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ActionNotice>{notice}</ActionNotice>}
      {isLoading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && data?.length === 0 && <EmptyState>No service requests have been submitted.</EmptyState>}
      {!isLoading && !error && data?.map((item) => {
        const actions: Array<'ACCEPTED' | 'REJECTED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED'> =
          item.status === 'PENDING_REVIEW'
            ? ['ACCEPTED', 'REJECTED']
            : requestTransitions[item.status] ?? []
        return (
          <OwnerRecordCard key={item.id} title={item.customer_name} reference={item.reference} status={item.status}
            actions={actions.map((status) => (
              <button
                key={status}
                className={`owner-button ${status === 'REJECTED' || status === 'CANCELLED' ? 'owner-button-danger' : 'owner-button-primary'}`}
                type="button"
                onClick={() => update(item, status)}
              >
                {status.replaceAll('_', ' ')}
              </button>
            ))}
          >
            <ContactDetails name={item.customer_name} phone={item.contact_number} email={item.contact_email} />
            <Detail label="Vehicle">{item.vehicle_make} {item.vehicle_model}</Detail>
            <Detail label="Service">{item.service_name} · {item.service_code}</Detail>
            <Detail label="Preferred date">{formatDate(item.preferred_date)}</Detail>
            <Detail label="Estimate">
              {item.estimated_price_minor === null
                ? 'Not available'
                : `${item.estimated_price_minor.toLocaleString()} minor units${item.estimate_is_sample ? ' · Sample estimate' : ''}`}
            </Detail>
            <Detail label="Submitted">{formatDate(item.created_at)}</Detail>
            <p className="owner-description">{item.issue_description}</p>
          </OwnerRecordCard>
        )
      })}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  )
}

export function BookingProposalsSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.bookingProposals(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function decide(item: BookingProposal, decision: 'APPROVE' | 'REJECT') {
    setDialog(createConfirmation(
      `${decision === 'APPROVE' ? 'Approve' : 'Reject'} proposal ${item.reference}?`,
      decision === 'APPROVE'
        ? 'The backend will verify availability and record the booking transactionally. A conflict will be shown without claiming success.'
        : 'The proposal will be rejected and no booking will be created.',
      decision === 'APPROVE' ? 'Approve proposal' : 'Reject proposal',
      async (reason) => {
        const result = await runOwnerAction(
          () => ownerApi.decideBookingProposal(item.id, decision, reason),
          onUnauthorized,
        )
        setNotice(
          result.decision === 'APPROVED'
            ? `Approval recorded. Booking ID: ${result.booking_id ?? 'not returned'}. Workflow resumption: ${result.workflow_resumption}; outbox: ${result.outbox_status}.`
            : `Proposal rejected. Outbox status: ${result.outbox_status}. No booking was created.`,
        )
        await refresh()
      },
    ))
  }

  return (
    <>
      <SectionIntro
        title="Booking proposals"
        description="Review requested times and priority. A proposal becomes a booking only after the backend approves it."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ActionNotice>{notice}</ActionNotice>}
      {isLoading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && data?.length === 0 && <EmptyState>No booking proposals have been submitted.</EmptyState>}
      {!isLoading && !error && data?.map((item) => (
        <OwnerRecordCard key={item.id} title={item.customer_name} reference={item.reference} status={item.status}
          actions={item.status === 'PENDING_OWNER_APPROVAL' ? (
            <>
              <button className="owner-button owner-button-primary" type="button" onClick={() => decide(item, 'APPROVE')}>
                <Check size={16} aria-hidden="true" />
                Approve proposal
              </button>
              <button className="owner-button owner-button-danger" type="button" onClick={() => decide(item, 'REJECT')}>
                <X size={16} aria-hidden="true" />
                Reject
              </button>
            </>
          ) : undefined}
        >
          <ContactDetails name={item.customer_name} phone={item.contact_number} />
          <Detail label="Vehicle">{item.vehicle_make} {item.vehicle_model}</Detail>
          <Detail label="Requested service">{item.service_name} · {item.service_code}</Detail>
          <Detail label="Preferred start">{formatDate(item.requested_start_at)}</Detail>
          <Detail label="Preferred end">{formatDate(item.requested_end_at)}</Detail>
          <Detail label="Proposed slot">
            {item.proposed_slot_starts_at
              ? `${formatDate(item.proposed_slot_starts_at)}${item.is_sample_slot ? ' · Sample slot' : ''}`
              : 'No slot proposed'}
          </Detail>
          <Detail label="Priority">{item.priority_category}</Detail>
          <Detail label="Priority reason">{item.priority_reason}</Detail>
          <Detail label="Assessment source">{item.assessment_source} · {formatDate(item.assessment_at)}</Detail>
        </OwnerRecordCard>
      ))}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  )
}

export function AppointmentsSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const loadBookings = useCallback(() => ownerApi.bookings(), [])
  const loadSlots = useCallback(() => ownerApi.slots(), [])
  const bookings = useOwnerResource(loadBookings, onUnauthorized)
  const slots = useOwnerResource(loadSlots, onUnauthorized)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [reschedulingId, setReschedulingId] = useState<string | null>(null)
  const [selectedSlot, setSelectedSlot] = useState('')

  function updateStatus(
    item: NonNullable<typeof bookings.data>[number],
    status: 'IN_PROGRESS' | 'CANCELLED' | 'COMPLETED',
  ) {
    setDialog(createConfirmation(
      `${status.replaceAll('_', ' ')} appointment ${item.reference}?`,
      'This change is validated by the booking service before it is saved.',
      `Confirm ${status.replaceAll('_', ' ').toLowerCase()}`,
      async (reason) => {
        const result = await runOwnerAction(
          () => ownerApi.updateBookingStatus(item.id, status, reason),
          onUnauthorized,
        )
        setNotice(`Appointment ${item.reference} status updated to ${result.status}.`)
        await bookings.refresh()
      },
    ))
  }

  function prepareReschedule(item: NonNullable<typeof bookings.data>[number]) {
    if (!selectedSlot) {
      setNotice('Choose an available configured slot before continuing.')
      return
    }
    const slot = slots.data?.find((candidate) => candidate.id === selectedSlot)
    if (!slot) {
      setNotice('That slot is no longer available in the loaded list. Refresh and choose again.')
      return
    }
    setDialog(createConfirmation(
      `Reschedule appointment ${item.reference}?`,
      `The backend will verify availability for ${formatDate(slot.starts_at)} before changing the booking.`,
      'Confirm reschedule',
      async (reason) => {
        const result = await runOwnerAction(
          () => ownerApi.rescheduleBooking(item.id, slot.id, reason),
          onUnauthorized,
        )
        setNotice(`Appointment rescheduled. New time: ${formatDate(result.starts_at)} (${result.status}).`)
        setReschedulingId(null)
        setSelectedSlot('')
        await bookings.refresh()
        await slots.refresh()
      },
    ))
  }

  const availableSlots = (serviceCode: string) =>
    (slots.data ?? []).filter((slot) =>
      slot.is_enabled &&
      !slot.is_booked &&
      new Date(slot.starts_at).getTime() > Date.now() &&
      (!slot.service_code || slot.service_code === serviceCode),
    )

  return (
    <>
      <SectionIntro
        title="Appointments"
        description="View confirmed bookings, update their supported status, or reschedule using an available configured slot."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => {
            void bookings.refresh()
            void slots.refresh()
          }}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ActionNotice>{notice}</ActionNotice>}
      {bookings.isLoading && <LoadingState />}
      {bookings.error && <ErrorState message={bookings.error} onRetry={() => void bookings.refresh()} />}
      {slots.error && <ErrorState message={`Slot list: ${slots.error}`} onRetry={() => void slots.refresh()} />}
      {!bookings.isLoading && !bookings.error && bookings.data?.length === 0 && <EmptyState>No appointments have been confirmed.</EmptyState>}
      {!bookings.isLoading && !bookings.error && bookings.data?.map((item) => {
        const nextStatuses: Array<'IN_PROGRESS' | 'CANCELLED' | 'COMPLETED'> =
          item.status === 'CONFIRMED'
            ? ['IN_PROGRESS', 'CANCELLED']
            : item.status === 'RESCHEDULE_PENDING'
              ? ['CANCELLED']
              : item.status === 'IN_PROGRESS'
                ? ['COMPLETED']
                : []
        const candidates = availableSlots(item.service_code)
        return (
          <OwnerRecordCard key={item.id} title={item.customer_name} reference={item.reference} status={item.status}
            actions={
              <>
                {nextStatuses.map((status) => (
                  <button
                    key={status}
                    className={`owner-button ${status === 'CANCELLED' ? 'owner-button-danger' : 'owner-button-primary'}`}
                    type="button"
                    onClick={() => updateStatus(item, status)}
                  >
                    {status.replaceAll('_', ' ')}
                  </button>
                ))}
                {['CONFIRMED', 'RESCHEDULE_PENDING'].includes(item.status) && (
                  <button
                    className="owner-button owner-button-subtle"
                    type="button"
                    disabled={slots.isLoading}
                    onClick={() => {
                      setReschedulingId(reschedulingId === item.id ? null : item.id)
                      setSelectedSlot('')
                    }}
                  >
                    <CalendarClock size={16} aria-hidden="true" />
                    Reschedule
                  </button>
                )}
              </>
            }
          >
            <ContactDetails name={item.customer_name} phone={item.contact_number} />
            <Detail label="Vehicle">{item.vehicle_make} {item.vehicle_model}</Detail>
            <Detail label="Service">{item.service_name} · {item.service_code}</Detail>
            <Detail label="Appointment">{formatDate(item.starts_at)} – {formatDate(item.ends_at)}</Detail>
            <Detail label="Confirmed">{formatDate(item.confirmed_at)}</Detail>
            {reschedulingId === item.id && (
              <div className="owner-reschedule">
                <label htmlFor={`slot-${item.id}`}>Available configured slot</label>
                <select
                  id={`slot-${item.id}`}
                  value={selectedSlot}
                  onChange={(event) => setSelectedSlot(event.target.value)}
                >
                  <option value="">Select a slot</option>
                  {candidates.map((slot) => (
                    <option key={slot.id} value={slot.id}>
                      {formatDate(slot.starts_at)}{slot.is_sample ? ' · Sample slot' : ''}
                    </option>
                  ))}
                </select>
                {candidates.length === 0 && <small>No available configured slots match this service.</small>}
                <button
                  className="owner-button owner-button-primary"
                  type="button"
                  disabled={!selectedSlot}
                  onClick={() => prepareReschedule(item)}
                >
                  Review reschedule
                </button>
              </div>
            )}
          </OwnerRecordCard>
        )
      })}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  )
}

const complaintTransitions: Record<string, Array<'UNDER_REVIEW' | 'ESCALATED' | 'RESOLVED' | 'CLOSED'>> = {
  OPEN: ['UNDER_REVIEW', 'ESCALATED', 'CLOSED'],
  UNDER_REVIEW: ['ESCALATED', 'RESOLVED', 'CLOSED'],
  ESCALATED: ['UNDER_REVIEW', 'RESOLVED', 'CLOSED'],
  RESOLVED: ['CLOSED'],
}

export function ComplaintsSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.complaints(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function update(item: Complaint, status: 'UNDER_REVIEW' | 'ESCALATED' | 'RESOLVED' | 'CLOSED') {
    setDialog(createConfirmation(
      `Update complaint ${item.reference}?`,
      status === 'RESOLVED'
        ? 'The complaint will only be shown as resolved after the backend confirms this status change.'
        : `Record this complaint as ${status.replaceAll('_', ' ').toLowerCase()}.`,
      `Set ${status.replaceAll('_', ' ').toLowerCase()}`,
      async (reason) => {
        const result = await runOwnerAction(
          () => ownerApi.updateComplaint(item.id, status, reason),
          onUnauthorized,
        )
        setNotice(`Complaint ${item.reference} status updated to ${result.status}.`)
        await refresh()
      },
    ))
  }

  return (
    <>
      <SectionIntro
        title="Customer complaints"
        description="Review complaint details and record only the supported status changes."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ActionNotice>{notice}</ActionNotice>}
      {isLoading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && data?.length === 0 && <EmptyState>No complaints have been recorded.</EmptyState>}
      {!isLoading && !error && data?.map((item) => (
        <OwnerRecordCard key={item.id} title={item.customer_name} reference={item.reference} status={item.status}
          actions={(complaintTransitions[item.status] ?? []).map((status) => (
            <button
              key={status}
              className={`owner-button ${status === 'RESOLVED' || status === 'CLOSED' ? 'owner-button-primary' : 'owner-button-subtle'}`}
              type="button"
              onClick={() => update(item, status)}
            >
              {status.replaceAll('_', ' ')}
            </button>
          ))}
        >
          <ContactDetails name={item.customer_name} phone={item.contact_number} />
          <Detail label="Vehicle">{item.vehicle_make} {item.vehicle_model}</Detail>
          <Detail label="Category">{item.category}</Detail>
          <Detail label="Severity">{item.severity}</Detail>
          <Detail label="Received">{formatDate(item.created_at)}</Detail>
          <p className="owner-description">{item.description}</p>
        </OwnerRecordCard>
      ))}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
      <ManualComplaintForm onCreated={() => void load()} />
    </>
  )
}

function ManualComplaintForm({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false)
  const [customerName, setCustomerName] = useState('')
  const [contactNumber, setContactNumber] = useState('')
  const [vehicleCategory, setVehicleCategory] = useState<'electric' | 'conventional'>('electric')
  const [complaintCategory, setComplaintCategory] = useState('service_quality')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    if (!customerName.trim() || !/^\d{10}$/.test(contactNumber.trim()) || !description.trim()) {
      setFeedback({ kind: 'error', text: 'Enter name, 10-digit phone, and complaint description.' })
      return
    }
    setBusy(true)
    setFeedback(null)
    try {
      const res = await ownerApi.createComplaint({
        customer_name: customerName.trim(),
        contact_number: contactNumber.trim(),
        vehicle_category: vehicleCategory,
        complaint_category: complaintCategory,
        description: description.trim(),
      })
      setFeedback({ kind: 'success', text: `Complaint ${res.reference} registered.` })
      setCustomerName('')
      setContactNumber('')
      setDescription('')
      setOpen(false)
      onCreated()
    } catch (err) {
      setFeedback({ kind: 'error', text: err instanceof Error ? err.message : 'Unable to register complaint.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="owner-manual-create">
      <button type="button" className="owner-btn-secondary" onClick={() => setOpen((v) => !v)}>
        {open ? 'Hide new complaint form' : '+ New complaint'}
      </button>
      {feedback && (
        <p className={`owner-form-feedback owner-form-feedback-${feedback.kind}`} role="status">
          {feedback.text}
        </p>
      )}
      {open && (
        <form className="owner-manual-form" onSubmit={handleSubmit}>
          <input value={customerName} onChange={(e) => setCustomerName(e.target.value)} placeholder="Customer name" aria-label="Customer name" required />
          <input value={contactNumber} onChange={(e) => setContactNumber(e.target.value)} placeholder="10-digit phone" aria-label="10-digit phone" required />
          <select value={vehicleCategory} onChange={(e) => setVehicleCategory(e.target.value as 'electric' | 'conventional')} aria-label="Vehicle category">
            <option value="electric">Electric</option>
            <option value="conventional">Conventional</option>
          </select>
          <select value={complaintCategory} onChange={(e) => setComplaintCategory(e.target.value)} aria-label="Complaint category">
            <option value="service_quality">Service quality</option>
            <option value="billing">Billing</option>
            <option value="delay">Delay</option>
            <option value="staff_behavior">Staff behavior</option>
            <option value="other">Other</option>
          </select>
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Complaint description" aria-label="Complaint description" required />
          <button type="submit" className="owner-btn-primary" disabled={busy}>
            {busy ? 'Saving...' : 'Save complaint'}
          </button>
        </form>
      )}
    </div>
  )
}

