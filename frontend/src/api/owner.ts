import { API_BASE_URL } from './chat'

export interface OwnerIdentity {
  id: string
  email: string
}

export interface DashboardCounts {
  pending_enquiries: number
  pending_service_requests: number
  pending_booking_proposals: number
  open_complaints: number
}

export interface Enquiry {
  id: string
  reference: string
  status: string
  issue_description: string | null
  created_at: string
  customer_name: string
  contact_number: string
  contact_email: string | null
  vehicle_make: string
  vehicle_model: string
  service_code: string | null
  service_name: string | null
  service_request_id: string | null
  service_request_reference: string | null
  service_request_status: string | null
}

export interface ServiceRequest {
  id: string
  reference: string
  status: string
  issue_description: string
  preferred_date: string | null
  estimated_price_minor: number | null
  estimate_is_sample: boolean
  created_at: string
  customer_name: string
  contact_number: string
  contact_email: string | null
  vehicle_make: string
  vehicle_model: string
  service_code: string
  service_name: string
}

export interface BookingProposal {
  id: string
  reference: string
  status: string
  requested_start_at: string | null
  requested_end_at: string | null
  priority_category: string
  priority_reason: string
  assessment_at: string
  assessment_source: string
  proposed_slot_starts_at: string | null
  is_sample_slot: boolean | null
  customer_name: string
  contact_number: string
  vehicle_make: string
  vehicle_model: string
  service_code: string
  service_name: string
  created_at: string
}

export interface Booking {
  id: string
  reference: string
  status: string
  starts_at: string
  ends_at: string
  confirmed_at: string
  customer_name: string
  contact_number: string
  vehicle_make: string
  vehicle_model: string
  service_code: string
  service_name: string
}

export interface Complaint {
  id: string
  reference: string
  status: string
  category: string
  severity: string
  description: string
  created_at: string
  customer_name: string
  contact_number: string
  vehicle_make: string
  vehicle_model: string
}

export interface Service {
  id: string
  service_code: string
  name: string
  vehicle_category: string
  description: string
  estimated_price_minor: number
  currency: string
  is_sample: boolean
  configuration_source: string
  is_active: boolean
}

export interface AppointmentSlot {
  id: string
  slot_code: string
  service_code: string | null
  vehicle_category: string | null
  starts_at: string
  ends_at: string
  is_enabled: boolean
  is_booked: boolean
  is_sample: boolean
  configuration_source: string
}

export interface AgentActivity {
  id: string
  agent_name: string
  intent: string | null
  execution_status: string
  duration_ms: number | null
  created_at: string
}

export interface StatusChange {
  status: string
}

export interface BookingDecision {
  decision: string
  booking_id: string | null
  outbox_event_id: string
  outbox_status: 'PENDING' | 'PROCESSING' | 'DELIVERED' | 'DEAD'
  workflow_resumption: 'DEFERRED'
}

export interface BookingReschedule {
  booking_id: string
  status: string
  starts_at: string
  ends_at: string
}

export interface ServiceInput {
  service_code: string
  name: string
  vehicle_category: 'conventional' | 'electric'
  description: string
  estimated_price_minor: number
  currency: string
}

export interface SlotInput {
  slot_code: string
  starts_at: string
  ends_at: string
  service_code?: string
  vehicle_category?: 'conventional' | 'electric'
}

export interface SlotCreated {
  id: string
  slot_code: string
  starts_at: string
  ends_at: string
  is_enabled: boolean
  is_sample: boolean
}

export class OwnerApiError extends Error {
  readonly status: number | null

  constructor(
    message: string,
    status: number | null,
  ) {
    super(message)
    this.name = 'OwnerApiError'
    this.status = status
  }
}

let csrfToken: string | null = null

function messageFromDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail.slice(0, 300)
  if (Array.isArray(detail)) return 'Please check the submitted information.'
  return null
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  protectWithCsrf = false,
): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (protectWithCsrf) {
    if (!csrfToken) await refreshCsrfToken()
    if (!csrfToken) {
      throw new OwnerApiError('Could not establish a verified owner session.', 403)
    }
    headers.set('X-CSRF-Token', csrfToken)
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      method,
      headers,
      credentials: 'include',
    })
  } catch {
    throw new OwnerApiError(
      'Could not reach the service. Check the connection and try again.',
      null,
    )
  }

  if (!response.ok) {
    let detail: unknown
    try {
      const body: unknown = await response.json()
      if (typeof body === 'object' && body !== null && 'detail' in body) {
        detail = body.detail
      }
    } catch {
      detail = null
    }

    const message =
      messageFromDetail(detail) ??
      (response.status === 401
        ? 'Your session has expired. Please sign in again.'
        : response.status === 403
          ? 'The request could not be verified. Refresh your session and try again.'
          : response.status === 409
            ? 'The requested change conflicts with the current record status.'
            : 'The request could not be completed. Please try again.')
    throw new OwnerApiError(message, response.status)
  }

  if (response.status === 204) return undefined as T
  try {
    return (await response.json()) as T
  } catch {
    throw new OwnerApiError('The server returned an invalid response.', response.status)
  }
}

async function refreshCsrfToken(): Promise<void> {
  const result = await request<{ csrf_token: string }>('/api/auth/csrf')
  csrfToken = result.csrf_token
}

export async function loginOwner(
  email: string,
  password: string,
): Promise<OwnerIdentity> {
  const result = await request<{
    owner: OwnerIdentity
    csrf_token: string
  }>(
    '/api/auth/login',
    {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    },
  )
  csrfToken = result.csrf_token
  return result.owner
}

export async function restoreOwnerSession(): Promise<OwnerIdentity> {
  const owner = await request<OwnerIdentity>('/api/auth/me')
  await refreshCsrfToken()
  return owner
}

export async function logoutOwner(): Promise<void> {
  await request<void>('/api/auth/logout', { method: 'POST' }, true)
  csrfToken = null
}

function get<T>(path: string): Promise<T> {
  return request<T>(path)
}

function mutate<T>(
  path: string,
  method: 'POST' | 'PATCH',
  body: unknown,
): Promise<T> {
  return request<T>(path, { method, body: JSON.stringify(body) }, true)
}

export const ownerApi = {
  dashboard: () => get<DashboardCounts>('/api/owner/dashboard'),
  enquiries: () => get<Enquiry[]>('/api/owner/enquiries?limit=100'),
  serviceRequests: () => get<ServiceRequest[]>('/api/owner/service-requests?limit=100'),
  bookingProposals: () => get<BookingProposal[]>('/api/owner/booking-proposals?limit=100'),
  bookings: () => get<Booking[]>('/api/owner/bookings?limit=100'),
  complaints: () => get<Complaint[]>('/api/owner/complaints?limit=100'),
  services: () => get<Service[]>('/api/owner/services'),
  slots: () => get<AppointmentSlot[]>('/api/owner/slots'),
  activity: () => get<AgentActivity[]>('/api/owner/agent-activity?limit=50'),
  decideEnquiry: (id: string, status: 'ACCEPTED' | 'REJECTED', reason?: string) =>
    mutate<StatusChange>(`/api/owner/enquiries/${id}/status`, 'PATCH', {
      status,
      reason: reason || null,
    }),
  updateServiceRequest: (
    id: string,
    status: 'ACCEPTED' | 'REJECTED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED',
    reason?: string,
  ) =>
    mutate<StatusChange>(`/api/owner/service-requests/${id}/status`, 'PATCH', {
      status,
      reason: reason || null,
    }),
  decideBookingProposal: (
    id: string,
    decision: 'APPROVE' | 'REJECT',
    reason?: string,
  ) =>
    mutate<BookingDecision>(`/api/owner/booking-proposals/${id}/decision`, 'POST', {
      decision,
      reason: reason || null,
    }),
  updateBookingStatus: (
    id: string,
    status: 'IN_PROGRESS' | 'CANCELLED' | 'COMPLETED',
    reason?: string,
  ) =>
    mutate<StatusChange>(`/api/owner/bookings/${id}/status`, 'PATCH', {
      status,
      reason: reason || null,
    }),
  rescheduleBooking: (id: string, slotId: string, reason?: string) =>
    mutate<BookingReschedule>(`/api/owner/bookings/${id}/reschedule`, 'POST', {
      slot_id: slotId,
      reason: reason || null,
    }),
  updateComplaint: (
    id: string,
    status: 'UNDER_REVIEW' | 'ESCALATED' | 'RESOLVED' | 'CLOSED',
    reason?: string,
  ) =>
    mutate<StatusChange>(`/api/owner/complaints/${id}/status`, 'PATCH', {
      status,
      reason: reason || null,
    }),
  createService: (service: ServiceInput) =>
    mutate<Service>('/api/owner/services', 'POST', service),
  updateService: (
    id: string,
    changes: Partial<Pick<Service, 'name' | 'description' | 'estimated_price_minor' | 'is_active'>>,
  ) => mutate<Service>(`/api/owner/services/${id}`, 'PATCH', changes),
  createSlot: (slot: SlotInput) => mutate<SlotCreated>('/api/owner/slots', 'POST', slot),
  setSlotEnabled: (id: string, isEnabled: boolean) =>
    mutate<StatusChange>(`/api/owner/slots/${id}`, 'PATCH', { is_enabled: isEnabled }),
  askAssistant: (message: string) =>
    mutate<OwnerAssistantResponse>('/api/owner/assistant', 'POST', { message }),
  executeAssistantAction: (action: OwnerAssistantActionProposal) =>
    mutate<Record<string, unknown>>(action.endpoint, action.method, action.payload),
  createEnquiry: (payload: Record<string, unknown>) =>
    mutate<{ reference: string; status: string; message: string }>('/api/owner/enquiries', 'POST', payload),
  createComplaint: (payload: Record<string, unknown>) =>
    mutate<{ reference: string; status: string; message: string }>('/api/owner/complaints', 'POST', payload),
}

export interface OwnerAssistantActionProposal {
  action_type: string
  target_id: string
  label: string
  summary: string
  endpoint: string
  method: 'POST' | 'PATCH'
  payload: Record<string, unknown>
}

export interface OwnerAssistantResponse {
  reply: string
  intent: string
  proposed_action: OwnerAssistantActionProposal | null
}
