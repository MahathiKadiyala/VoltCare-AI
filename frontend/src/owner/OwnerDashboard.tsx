import { useEffect, useState, type MouseEvent as ReactMouseEvent } from 'react'
import {
  Activity,
  ArrowLeft,
  CalendarCheck,
  CalendarClock,
  ClipboardList,
  Clock,
  LayoutDashboard,
  LogOut,
  MessageSquareText,
  ShieldAlert,
  Wrench,
  Zap,
} from 'lucide-react'
import {
  OwnerApiError,
  ownerApi,
  type BookingProposal,
  type Complaint,
  type DashboardCounts,
  type Enquiry,
  type OwnerIdentity,
  type ServiceRequest,
} from '../api/owner'
import { formatDate } from './formatters'
import { OwnerAssistant } from './OwnerAssistant'
import {
  AgentActivitySection,
  AppointmentsSection,
  BookingProposalsSection,
  ComplaintsSection,
  EnquiriesSection,
  OverviewSection,
  ServicesSection,
  ServiceRequestsSection,
  SlotsSection,
} from './OwnerSections'

const navigation = [
  { path: '/owner', label: 'Overview', key: 'overview' },
  { path: '/owner/enquiries', label: 'Enquiries', key: 'enquiries' },
  { path: '/owner/service-requests', label: 'Service requests', key: 'service-requests' },
  { path: '/owner/booking-proposals', label: 'Booking proposals', key: 'booking-proposals' },
  { path: '/owner/appointments', label: 'Appointments', key: 'appointments' },
  { path: '/owner/complaints', label: 'Complaints', key: 'complaints' },
  { path: '/owner/services', label: 'Services & prices', key: 'services' },
  { path: '/owner/slots', label: 'Appointment slots', key: 'slots' },
  { path: '/owner/agent-activity', label: 'Agent activity', key: 'agent-activity' },
] as const

type OwnerDashboardProps = {
  owner: OwnerIdentity
  path: string
  onNavigate: (path: string) => void
  onLogout: () => void
  onUnauthorized: () => void
  logoutError: string | null
}

interface PendingItem {
  id: string
  type: string
  reference: string
  status: string
  createdAt: string
  path: string
}

function collectPendingItems(
  enquiries: Enquiry[],
  serviceRequests: ServiceRequest[],
  proposals: BookingProposal[],
  complaints: Complaint[],
): PendingItem[] {
  return [
    ...enquiries
      .filter((item) => item.status === 'SUBMITTED')
      .map((item) => ({
        id: `enquiry-${item.id}`,
        type: 'Enquiry',
        reference: item.reference,
        status: 'Submitted',
        createdAt: item.created_at,
        path: '/owner/enquiries',
      })),
    ...serviceRequests
      .filter((item) => item.status === 'PENDING_REVIEW')
      .map((item) => ({
        id: `service-request-${item.id}`,
        type: 'Service request',
        reference: item.reference,
        status: 'Pending review',
        createdAt: item.created_at,
        path: '/owner/service-requests',
      })),
    ...proposals
      .filter((item) => item.status === 'PENDING_OWNER_APPROVAL')
      .map((item) => ({
        id: `booking-proposal-${item.id}`,
        type: 'Booking proposal',
        reference: item.reference,
        status: 'Awaiting owner approval',
        createdAt: item.created_at,
        path: '/owner/booking-proposals',
      })),
    ...complaints
      .filter((item) => ['OPEN', 'UNDER_REVIEW', 'ESCALATED'].includes(item.status))
      .map((item) => ({
        id: `complaint-${item.id}`,
        type: 'Complaint',
        reference: item.reference,
        status: item.status.replaceAll('_', ' ').toLowerCase(),
        createdAt: item.created_at,
        path: '/owner/complaints',
      })),
  ].sort(
    (left, right) =>
      new Date(right.createdAt).getTime() - new Date(left.createdAt).getTime(),
  )
}

export function OwnerDashboard({
  owner,
  path,
  onNavigate,
  onLogout,
  onUnauthorized,
  logoutError,
}: OwnerDashboardProps) {
  const active = navigation.find((item) => item.path === path) ?? navigation[0]
  const [pendingCounts, setPendingCounts] = useState<DashboardCounts | null>(null)
  const [assistantMode, setAssistantMode] = useState<'open' | 'minimized' | 'closed'>('open')
  const [assistantWidth, setAssistantWidth] = useState(340)
  const [isExpanded, setIsExpanded] = useState(false)

  function handleResizeStart(event: ReactMouseEvent<HTMLDivElement>) {
    event.preventDefault()
    const startX = event.clientX
    const startWidth = assistantWidth
    document.body.style.userSelect = 'none'

    function onMouseMove(moveEvent: MouseEvent) {
      const nextWidth = Math.min(520, Math.max(300, startWidth + (startX - moveEvent.clientX)))
      setAssistantWidth(nextWidth)
      setIsExpanded(nextWidth >= 460)
    }

    function onMouseUp() {
      document.body.style.userSelect = ''
      window.removeEventListener('mousemove', onMouseMove)
      window.removeEventListener('mouseup', onMouseUp)
    }

    window.addEventListener('mousemove', onMouseMove)
    window.addEventListener('mouseup', onMouseUp)
  }

  function handleToggleExpand() {
    if (isExpanded) {
      setIsExpanded(false)
      setAssistantWidth(340)
    } else {
      setIsExpanded(true)
      setAssistantWidth(500)
    }
  }
  const [pendingItems, setPendingItems] = useState<PendingItem[]>([])
  const [notificationError, setNotificationError] = useState<string | null>(null)
  const [notificationRefresh, setNotificationRefresh] = useState(0)
  const [sectionRefresh, setSectionRefresh] = useState(0)

  useEffect(() => {
    let active = true
    let refreshing = false
    let timer: number | undefined

    async function refreshPendingItems() {
      if (refreshing) return
      refreshing = true
      try {
        const [counts, enquiries, serviceRequests, proposals, complaints] =
          await Promise.all([
            ownerApi.dashboard(),
            ownerApi.enquiries(),
            ownerApi.serviceRequests(),
            ownerApi.bookingProposals(),
            ownerApi.complaints(),
          ])
        if (active) {
          setPendingCounts(counts)
          setPendingItems(
            collectPendingItems(enquiries, serviceRequests, proposals, complaints),
          )
          setNotificationError(null)
        }
      } catch (error) {
        if (error instanceof OwnerApiError && error.status === 401) {
          onUnauthorized()
        } else if (active) {
          setNotificationError(
            error instanceof Error
              ? `Pending requests could not be refreshed: ${error.message}`
              : 'Pending requests could not be refreshed.',
          )
        }
      } finally {
        refreshing = false
        if (active) {
          timer = window.setTimeout(() => void refreshPendingItems(), 30_000)
        }
      }
    }

    function refreshWhenVisible() {
      if (document.visibilityState === 'visible') {
        if (timer !== undefined) window.clearTimeout(timer)
        void refreshPendingItems()
      }
    }

    void refreshPendingItems()
    document.addEventListener('visibilitychange', refreshWhenVisible)
    return () => {
      active = false
      if (timer !== undefined) window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', refreshWhenVisible)
    }
  }, [onUnauthorized, notificationRefresh])

  const pendingTotal = pendingCounts
    ? pendingCounts.pending_enquiries +
      pendingCounts.pending_service_requests +
      pendingCounts.pending_booking_proposals +
      pendingCounts.open_complaints
    : 0

  function countForNavigation(key: (typeof navigation)[number]['key']) {
    if (!pendingCounts) return 0
    switch (key) {
      case 'overview':
        return pendingTotal
      case 'enquiries':
        return pendingCounts.pending_enquiries
      case 'service-requests':
        return pendingCounts.pending_service_requests
      case 'booking-proposals':
        return pendingCounts.pending_booking_proposals
      case 'complaints':
        return pendingCounts.open_complaints
      default:
        return 0
    }
  }

  function renderSection() {
    switch (active.key) {
      case 'overview':
        return <OverviewSection key={sectionRefresh} onNavigate={onNavigate} onUnauthorized={onUnauthorized} />
      case 'enquiries':
        return <EnquiriesSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'service-requests':
        return <ServiceRequestsSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'booking-proposals':
        return <BookingProposalsSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'appointments':
        return <AppointmentsSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'complaints':
        return <ComplaintsSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'services':
        return <ServicesSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'slots':
        return <SlotsSection key={sectionRefresh} onUnauthorized={onUnauthorized} />
      case 'agent-activity':
        return <AgentActivitySection key={sectionRefresh} onUnauthorized={onUnauthorized} />
    }
  }

  function openPendingItem(item: PendingItem) {
    if (item.path === path) {
      setSectionRefresh((current) => current + 1)
      return
    }
    onNavigate(item.path)
  }

function NavIcon({ itemKey }: { itemKey: (typeof navigation)[number]['key'] }) {
  switch (itemKey) {
    case 'overview':
      return <LayoutDashboard size={18} aria-hidden="true" />
    case 'enquiries':
      return <MessageSquareText size={18} aria-hidden="true" />
    case 'service-requests':
      return <ClipboardList size={18} aria-hidden="true" />
    case 'booking-proposals':
      return <CalendarClock size={18} aria-hidden="true" />
    case 'appointments':
      return <CalendarCheck size={18} aria-hidden="true" />
    case 'complaints':
      return <ShieldAlert size={18} aria-hidden="true" />
    case 'services':
      return <Wrench size={18} aria-hidden="true" />
    case 'slots':
      return <Clock size={18} aria-hidden="true" />
    case 'agent-activity':
      return <Activity size={18} aria-hidden="true" />
  }
}

  return (
    <div
      className={`owner-layout${assistantMode === 'open' ? ' owner-layout-with-assistant' : ''}`}
      style={
        assistantMode === 'open'
          ? { gridTemplateColumns: `272px minmax(0, 1fr) ${assistantWidth}px` }
          : undefined
      }
    >
      <aside className="owner-sidebar">
        <a className="owner-brand" href="/owner" onClick={(event) => {
          event.preventDefault()
          onNavigate('/owner')
        }}>
          <span className="owner-brand-icon" aria-hidden="true">
            <Zap size={20} strokeWidth={2.25} />
          </span>
          <span><strong>VoltCare <em>AI</em></strong><small>OWNER PORTAL</small></span>
        </a>
        <div className="owner-nav-label">WORKSPACE</div>
        <nav className="owner-navigation" aria-label="Owner dashboard">
          {navigation.map((item) => {
            const count = countForNavigation(item.key)
            return (
              <button
                key={item.path}
                className={`owner-nav-item ${active.key === item.key ? 'active' : ''}`}
                type="button"
                aria-current={active.key === item.key ? 'page' : undefined}
                onClick={() => onNavigate(item.path)}
              >
                <NavIcon itemKey={item.key} />
                {item.label}
                {count > 0 && (
                  <span className="owner-nav-count" aria-label={`${count} pending`}>
                    {count > 99 ? '99+' : count}
                  </span>
                )}
              </button>
            )
          })}
        </nav>
        <a className="owner-chat-link" href="/">
          <ArrowLeft size={16} aria-hidden="true" />
          Customer AI agent
        </a>
      </aside>

      <div className="owner-main">
        <header className="owner-topbar">
          <div className="owner-topbar-title">
            <span>VoltCare AI / Owner portal</span>
            <h1>{active.label}</h1>
          </div>
          <div className="owner-account">
            <span className="owner-account-avatar" aria-hidden="true">
              {owner.email.slice(0, 1).toUpperCase()}
            </span>
            <span className="owner-account-email">{owner.email}</span>
            <button className="owner-button owner-button-subtle owner-logout" type="button" onClick={onLogout}>
              <LogOut size={16} aria-hidden="true" />
              Log out
            </button>
          </div>
        </header>

        <main className="owner-content">
          {logoutError && <div className="owner-error" role="alert">{logoutError}</div>}
          {notificationError && (
            <div className="owner-notification-error" role="status">
              <span>{notificationError}</span>
              <button
                className="owner-button owner-button-subtle"
                type="button"
                onClick={() => setNotificationRefresh((current) => current + 1)}
              >
                Retry
              </button>
            </div>
          )}
          {pendingCounts && pendingTotal > 0 && (
            <section
              className="owner-pending-alert"
              aria-label="Pending owner requests"
              aria-live="polite"
            >
              <div className="owner-pending-alert-heading">
                <span className="owner-pending-total" aria-hidden="true">
                  {pendingTotal > 99 ? '99+' : pendingTotal}
                </span>
                <div>
                  <h2>Requests need your review</h2>
                  <p>Live pending items refresh every 30 seconds.</p>
                </div>
              </div>
              {pendingItems.length > 0 ? (
                <div className="owner-pending-list">
                  {pendingItems.slice(0, 5).map((item) => (
                    <button
                      className="owner-pending-item"
                      key={item.id}
                      type="button"
                      onClick={() => openPendingItem(item)}
                    >
                      <span>
                        <strong>{item.type}</strong>
                        <small>{item.reference}</small>
                      </span>
                      <span className="owner-pending-status">{item.status}</span>
                      <small className="owner-pending-date">{formatDate(item.createdAt)}</small>
                    </button>
                  ))}
                </div>
              ) : (
                <p className="owner-pending-empty">
                  Pending counts are available, but no recent references were returned.
                </p>
              )}
            </section>
          )}
          {renderSection()}
        </main>
      </div>
      <OwnerAssistant
        isOpen={assistantMode === 'open'}
        isMinimized={assistantMode === 'minimized'}
        isExpanded={isExpanded}
        onOpen={() => setAssistantMode('open')}
        onMinimize={() => setAssistantMode('minimized')}
        onClose={() => setAssistantMode('closed')}
        onToggleExpand={handleToggleExpand}
        onResizeStart={handleResizeStart}
        onUnauthorized={onUnauthorized}
      />
    </div>
  )
}
