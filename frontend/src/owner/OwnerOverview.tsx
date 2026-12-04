import { useCallback } from 'react'
import { ArrowRight, RefreshCw } from 'lucide-react'
import {
  ownerApi,
  type AgentActivity,
  type Booking,
  type DashboardCounts,
} from '../api/owner'
import { ErrorState, EmptyState, LoadingState } from '../components/OwnerFeedback'
import { formatDate } from './formatters'
import { useOwnerResource } from './useOwnerResource'
import {
  Detail,
  OwnerPanel,
  SectionIntro,
  StatusPill,
} from './OwnerUi'

interface OverviewData {
  counts: DashboardCounts
  bookings: Booking[]
  activity: AgentActivity[]
  loadedAt: number
}

export function OwnerOverview({
  onNavigate,
  onUnauthorized,
}: {
  onNavigate: (path: string) => void
  onUnauthorized: () => void
}) {
  const loadOverview = useCallback(async (): Promise<OverviewData> => {
    const loadedAt = Date.now()
    const [counts, bookings, activity] = await Promise.all([
      ownerApi.dashboard(),
      ownerApi.bookings(),
      ownerApi.activity(),
    ])
    return { counts, bookings, activity, loadedAt }
  }, [])
  const { data, isLoading, error, refresh } = useOwnerResource(
    loadOverview,
    onUnauthorized,
  )

  if (isLoading) return <LoadingState label="Loading your operations…" />
  if (error || !data) {
    return (
      <ErrorState
        message={error ?? 'Could not load the dashboard.'}
        onRetry={() => void refresh()}
      />
    )
  }

  const stats = [
    { label: 'Pending enquiries', value: data.counts.pending_enquiries, path: '/owner/enquiries' },
    { label: 'Pending service requests', value: data.counts.pending_service_requests, path: '/owner/service-requests' },
    { label: 'Booking proposals to review', value: data.counts.pending_booking_proposals, path: '/owner/booking-proposals' },
    { label: 'Open complaints', value: data.counts.open_complaints, path: '/owner/complaints' },
  ]
  const upcoming = data.bookings
    .filter((booking) =>
      ['CONFIRMED', 'RESCHEDULE_PENDING'].includes(booking.status) &&
      new Date(booking.starts_at).getTime() >= data.loadedAt,
    )
    .sort((left, right) => left.starts_at.localeCompare(right.starts_at))
    .slice(0, 5)

  return (
    <>
      <SectionIntro
        title="Business at a glance"
        description="Live operational counts and the next appointments from your records."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      <div className="owner-stats-grid">
        {stats.map((stat) => (
          <button
            key={stat.label}
            className="owner-stat-card"
            type="button"
            onClick={() => onNavigate(stat.path)}
          >
            <span>{stat.label}</span>
            <strong>{stat.value}</strong>
            <small>View records <ArrowRight size={15} aria-hidden="true" /></small>
          </button>
        ))}
      </div>
      <div className="owner-overview-columns">
        <OwnerPanel title="Upcoming appointments">
          {upcoming.length === 0 ? (
            <EmptyState>No upcoming confirmed appointments.</EmptyState>
          ) : (
            <div className="owner-compact-list">
              {upcoming.map((booking) => (
                <button
                  type="button"
                  className="owner-compact-row"
                  key={booking.id}
                  onClick={() => onNavigate('/owner/appointments')}
                >
                  <span className="owner-compact-date">{formatDate(booking.starts_at)}</span>
                  <span className="owner-compact-main">
                    <strong>{booking.customer_name} · {booking.vehicle_make} {booking.vehicle_model}</strong>
                    <small>{booking.service_name} · {booking.reference}</small>
                  </span>
                  <StatusPill status={booking.status} />
                </button>
              ))}
            </div>
          )}
        </OwnerPanel>
        <OwnerPanel title="Recent agent activity">
          {data.activity.length === 0 ? (
            <EmptyState>No agent activity has been recorded.</EmptyState>
          ) : (
            <div className="owner-activity-list">
              {data.activity.slice(0, 5).map((activity) => (
                <div className="owner-activity-row" key={activity.id}>
                  <span className="owner-activity-mark" aria-hidden="true" />
                  <div className="owner-activity-info">
                    <strong>{activity.agent_name}</strong>
                    <small>
                      {activity.intent ?? 'No intent recorded'} · Activity {activity.id.slice(0, 8)}
                    </small>
                  </div>
                  <div className="owner-activity-result">
                    <StatusPill status={activity.execution_status} />
                    <small>{formatDate(activity.created_at)}</small>
                  </div>
                </div>
              ))}
            </div>
          )}
          <button
            className="owner-button owner-button-subtle owner-panel-link"
            type="button"
            onClick={() => onNavigate('/owner/agent-activity')}
          >
            View all activity
          </button>
        </OwnerPanel>
      </div>
      <div className="owner-overview-footnote">
        <Detail label="Data source">Live records from the owner API</Detail>
      </div>
    </>
  )
}
