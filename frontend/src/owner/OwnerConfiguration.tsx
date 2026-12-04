import { useCallback, useState, type FormEvent } from 'react'
import {
  Bot,
  CalendarCheck,
  CheckCircle2,
  HelpCircle,
  MessageSquareText,
  Pencil,
  Plus,
  Power,
  RefreshCw,
  ShieldAlert,
  Wrench,
} from 'lucide-react'
import {
  ownerApi,
  type AgentActivity,
  type AppointmentSlot,
  type Service,
  type ServiceInput,
  type SlotInput,
} from '../api/owner'
import {
  ConfirmationDialog,
  type ConfirmationRequest,
  EmptyState,
  ErrorState,
  LoadingState,
} from '../components/OwnerFeedback'
import { formatDate, formatMoney } from './formatters'
import { runOwnerAction, useOwnerResource } from './useOwnerResource'
import {
  Detail,
  OwnerRecordCard,
  SectionIntro,
} from './OwnerUi'

function ResultNotice({ children }: { children: string }) {
  return (
    <div className="owner-action-notice" role="status">
      <CheckCircle2 size={18} aria-hidden="true" />
      <span>{children}</span>
    </div>
  )
}

function actionErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'The requested change could not be completed.'
}

function ServiceForm({
  initial,
  onCancel,
  onSave,
}: {
  initial?: Service
  onCancel?: () => void
  onSave: (service: ServiceInput | Partial<ServiceInput>) => Promise<void>
}) {
  const [serviceCode, setServiceCode] = useState(initial?.service_code ?? '')
  const [name, setName] = useState(initial?.name ?? '')
  const [vehicleCategory, setVehicleCategory] = useState<'conventional' | 'electric'>(
    initial?.vehicle_category === 'electric' ? 'electric' : 'conventional',
  )
  const [description, setDescription] = useState(initial?.description ?? '')
  const [amount, setAmount] = useState(
    initial ? (initial.estimated_price_minor / 100).toFixed(2) : '',
  )
  const [currency, setCurrency] = useState(initial?.currency ?? 'INR')
  const [error, setError] = useState<string | null>(null)
  const [isSaving, setIsSaving] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const parsedAmount = Number(amount)
    if (!Number.isFinite(parsedAmount) || parsedAmount < 0) {
      setError('Enter a non-negative price.')
      return
    }

    setIsSaving(true)
    setError(null)
    try {
      if (initial) {
        await onSave({
          name: name.trim(),
          description: description.trim(),
          estimated_price_minor: Math.round(parsedAmount * 100),
        })
      } else {
        await onSave({
          service_code: serviceCode.trim(),
          name: name.trim(),
          vehicle_category: vehicleCategory,
          description: description.trim(),
          estimated_price_minor: Math.round(parsedAmount * 100),
          currency: currency.toUpperCase(),
        })
      }
      if (!initial) {
        setServiceCode('')
        setName('')
        setDescription('')
        setAmount('')
      }
    } catch (saveError) {
      setError(actionErrorMessage(saveError))
    } finally {
      setIsSaving(false)
    }
  }

  return (
    <form className="owner-form-grid" onSubmit={submit}>
      {!initial && (
        <label>
          Service code
          <input value={serviceCode} onChange={(event) => setServiceCode(event.target.value)} required minLength={1} maxLength={64} pattern="[A-Za-z0-9_\-]+" />
        </label>
      )}
      <label>
        Service name
        <input value={name} onChange={(event) => setName(event.target.value)} required minLength={2} maxLength={120} />
      </label>
      {!initial && (
        <label>
          Vehicle category
          <select value={vehicleCategory} onChange={(event) => setVehicleCategory(event.target.value as 'conventional' | 'electric')}>
            <option value="conventional">Conventional</option>
            <option value="electric">Electric</option>
          </select>
        </label>
      )}
      <label className="owner-form-wide">
        Description
        <textarea value={description} onChange={(event) => setDescription(event.target.value)} required minLength={5} maxLength={4000} rows={3} />
      </label>
      <label>
        Price
        <input type="number" value={amount} onChange={(event) => setAmount(event.target.value)} required min="0" step="0.01" />
      </label>
      {!initial && (
        <label>
          Currency
          <input value={currency} onChange={(event) => setCurrency(event.target.value.toUpperCase())} required minLength={3} maxLength={3} pattern="[A-Z]{3}" />
        </label>
      )}
      {error && <p className="owner-form-error owner-form-wide" role="alert">{error}</p>}
      <div className="owner-form-actions owner-form-wide">
        {onCancel && <button className="owner-button owner-button-subtle" type="button" onClick={onCancel}>Cancel</button>}
        <button className="owner-button owner-button-primary" type="submit" disabled={isSaving}>
          {isSaving ? 'Saving…' : initial ? 'Save changes' : 'Add service'}
        </button>
      </div>
    </form>
  )
}

export function ServicesSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.services(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [notice, setNotice] = useState<string | null>(null)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)

  async function createService(values: ServiceInput | Partial<ServiceInput>) {
    if (
      !('service_code' in values) ||
      !values.service_code ||
      !values.name ||
      !values.vehicle_category ||
      !values.description ||
      values.estimated_price_minor === undefined ||
      !values.currency
    ) {
      throw new Error('Complete all required service fields.')
    }
    const payload: ServiceInput = {
      service_code: values.service_code,
      name: values.name,
      vehicle_category: values.vehicle_category,
      description: values.description,
      estimated_price_minor: values.estimated_price_minor,
      currency: values.currency,
    }
    await runOwnerAction(() => ownerApi.createService(payload), onUnauthorized)
    setNotice(`Service ${payload.service_code} was created.`)
    await refresh()
  }

  async function updateService(item: Service, changes: Partial<ServiceInput>) {
    await runOwnerAction(() => ownerApi.updateService(item.id, changes), onUnauthorized)
    setNotice(`Service ${item.service_code} was updated.`)
    setEditingId(null)
    await refresh()
  }

  function toggleService(item: Service) {
    setDialog({
      title: `${item.is_active ? 'Disable' : 'Enable'} ${item.name}?`,
      description: item.is_active
        ? 'Disabled services will no longer be offered for new customer requests.'
        : 'This service will become available for new customer requests.',
      confirmLabel: item.is_active ? 'Disable service' : 'Enable service',
      onConfirm: async () => {
        await runOwnerAction(
          () => ownerApi.updateService(item.id, { is_active: !item.is_active }),
          onUnauthorized,
        )
        setNotice(`Service ${item.service_code} is now ${item.is_active ? 'disabled' : 'enabled'}.`)
        await refresh()
      },
    })
  }

  return (
    <>
      <SectionIntro
        title="Services and prices"
        description="Manage configured services. Sample data is labelled separately and is not represented as a live business price."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ResultNotice>{notice}</ResultNotice>}
      <details className="owner-create-panel">
        <summary>
          <Plus size={16} aria-hidden="true" />
          Add a service
        </summary>
        <ServiceForm onSave={createService} />
      </details>
      {isLoading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && data?.length === 0 && <EmptyState>No services are configured.</EmptyState>}
      {!isLoading && !error && data?.map((item) => (
        <OwnerRecordCard key={item.id} title={item.name} reference={item.service_code} status={item.is_active ? 'ACTIVE' : 'INACTIVE'}
          actions={
            <>
              <button className="owner-button owner-button-subtle" type="button" onClick={() => setEditingId(editingId === item.id ? null : item.id)}>
                <Pencil size={16} aria-hidden="true" />
                {editingId === item.id ? 'Close editor' : 'Edit'}
              </button>
              <button className={`owner-button ${item.is_active ? 'owner-button-danger' : 'owner-button-primary'}`} type="button" onClick={() => toggleService(item)}>
                <Power size={16} aria-hidden="true" />
                {item.is_active ? 'Disable' : 'Enable'}
              </button>
            </>
          }
        >
          <Detail label="Vehicle category">{item.vehicle_category}</Detail>
          <Detail label="Price">{formatMoney(item.estimated_price_minor, item.currency)}</Detail>
          <Detail label="Configuration">{item.is_sample ? 'Sample data' : item.configuration_source.replaceAll('_', ' ')}</Detail>
          <p className="owner-description">{item.description}</p>
          {editingId === item.id && (
            <div className="owner-inline-editor">
              <ServiceForm
                initial={item}
                onCancel={() => setEditingId(null)}
                onSave={(changes) => updateService(item, changes)}
              />
            </div>
          )}
        </OwnerRecordCard>
      ))}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  )
}

function SlotForm({
  services,
  onCreate,
}: {
  services: Service[]
  onCreate: (slot: SlotInput) => Promise<void>
}) {
  const [slotCode, setSlotCode] = useState('')
  const [startsAt, setStartsAt] = useState('')
  const [endsAt, setEndsAt] = useState('')
  const [serviceCode, setServiceCode] = useState('')
  const [vehicleCategory, setVehicleCategory] = useState<'conventional' | 'electric' | ''>('')
  const [error, setError] = useState<string | null>(null)
  const [isSaving, setIsSaving] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const start = new Date(startsAt)
    const end = new Date(endsAt)
    if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || end <= start) {
      setError('Choose a valid start and end time; the end must be later.')
      return
    }
    const category = vehicleCategory || undefined
    if (!serviceCode && !category) {
      setError('Select a service or vehicle category for this slot.')
      return
    }
    setIsSaving(true)
    setError(null)
    try {
      await onCreate({
        slot_code: slotCode.trim(),
        starts_at: start.toISOString(),
        ends_at: end.toISOString(),
        ...(serviceCode ? { service_code: serviceCode } : category ? { vehicle_category: category } : {}),
      })
      setSlotCode('')
      setStartsAt('')
      setEndsAt('')
    } catch (createError) {
      setError(actionErrorMessage(createError))
    } finally {
      setIsSaving(false)
    }
  }

  return (
    <form className="owner-form-grid" onSubmit={submit}>
      <label>
        Slot code
        <input value={slotCode} onChange={(event) => setSlotCode(event.target.value)} required minLength={1} maxLength={80} pattern="[A-Za-z0-9_\-]+" />
      </label>
      <label>
        Service (optional)
        <select value={serviceCode} onChange={(event) => setServiceCode(event.target.value)}>
          <option value="">Use vehicle category</option>
          {services.filter((service) => service.is_active).map((service) => (
            <option key={service.id} value={service.service_code}>{service.name} ({service.service_code})</option>
          ))}
        </select>
      </label>
      {!serviceCode && (
        <label>
          Vehicle category
          <select value={vehicleCategory} onChange={(event) => setVehicleCategory(event.target.value as typeof vehicleCategory)}>
            <option value="">Select category</option>
            <option value="conventional">Conventional</option>
            <option value="electric">Electric</option>
          </select>
        </label>
      )}
      <label>
        Starts at
        <input type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} required />
      </label>
      <label>
        Ends at
        <input type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} required />
      </label>
      {error && <p className="owner-form-error owner-form-wide" role="alert">{error}</p>}
      <div className="owner-form-actions owner-form-wide">
        <button className="owner-button owner-button-primary" type="submit" disabled={isSaving}>
          {isSaving ? 'Saving…' : 'Add configured slot'}
        </button>
      </div>
    </form>
  )
}

export function SlotsSection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const loadSlots = useCallback(() => ownerApi.slots(), [])
  const loadServices = useCallback(() => ownerApi.services(), [])
  const slots = useOwnerResource(loadSlots, onUnauthorized)
  const services = useOwnerResource(loadServices, onUnauthorized)
  const [notice, setNotice] = useState<string | null>(null)
  const [dialog, setDialog] = useState<ConfirmationRequest | null>(null)

  async function createSlot(slot: SlotInput) {
    const result = await runOwnerAction(() => ownerApi.createSlot(slot), onUnauthorized)
    setNotice(`Slot ${result.slot_code} created as business-configured availability.`)
    await slots.refresh()
  }

  function toggleSlot(item: AppointmentSlot) {
    setDialog({
      title: `${item.is_enabled ? 'Disable' : 'Enable'} slot ${item.slot_code}?`,
      description: item.is_booked
        ? 'This slot has an active booking; the backend may reject disabling it.'
        : 'The backend validates the slot state before applying this change.',
      confirmLabel: item.is_enabled ? 'Disable slot' : 'Enable slot',
      onConfirm: async () => {
        const result = await runOwnerAction(
          () => ownerApi.setSlotEnabled(item.id, !item.is_enabled),
          onUnauthorized,
        )
        setNotice(`Slot ${item.slot_code} marked ${result.status.toLowerCase()}.`)
        await slots.refresh()
      },
    })
  }

  return (
    <>
      <SectionIntro
        title="Appointment slots"
        description="Manage configured appointment availability. No slots are invented; sample slots remain clearly labelled."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => {
            void slots.refresh()
            void services.refresh()
          }}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />
      {notice && <ResultNotice>{notice}</ResultNotice>}
      <details className="owner-create-panel">
        <summary>
          <Plus size={16} aria-hidden="true" />
          Add an appointment slot
        </summary>
        {services.isLoading ? <LoadingState label="Loading configured services…" /> : (
          <SlotForm
            services={services.data ?? []}
            onCreate={createSlot}
          />
        )}
        {services.error && <ErrorState message={services.error} onRetry={() => void services.refresh()} />}
      </details>
      {slots.isLoading && <LoadingState />}
      {slots.error && <ErrorState message={slots.error} onRetry={() => void slots.refresh()} />}
      {!slots.isLoading && !slots.error && slots.data?.length === 0 && <EmptyState>No appointment slots are configured.</EmptyState>}
      {!slots.isLoading && !slots.error && slots.data?.map((item) => (
        <OwnerRecordCard key={item.id} title={item.slot_code} reference={item.service_code ?? item.vehicle_category ?? 'General slot'} status={item.is_enabled ? 'ENABLED' : 'DISABLED'}
          actions={
            <button
              className={`owner-button ${item.is_enabled ? 'owner-button-danger' : 'owner-button-primary'}`}
              type="button"
              onClick={() => toggleSlot(item)}
              disabled={item.is_booked && item.is_enabled}
            >
              {item.is_enabled ? 'Disable slot' : 'Enable slot'}
            </button>
          }
        >
          <Detail label="Starts">{formatDate(item.starts_at)}</Detail>
          <Detail label="Ends">{formatDate(item.ends_at)}</Detail>
          <Detail label="Service">{item.service_code ?? 'Any configured service for category'}</Detail>
          <Detail label="Vehicle category">{item.vehicle_category ?? 'From service'}</Detail>
          <Detail label="Booking">{item.is_booked ? 'Booked' : 'Available'}</Detail>
          <Detail label="Configuration">{item.is_sample ? 'Sample data' : item.configuration_source.replaceAll('_', ' ')}</Detail>
        </OwnerRecordCard>
      ))}
      {dialog && <ConfirmationDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  )
}

const AGENT_ROSTER = [
  { key: 'supervisor', label: 'Supervisor', role: 'Routes customer requests' },
  { key: 'faq', label: 'FAQ Agent', role: 'Verified policy & workflow answers' },
  { key: 'service', label: 'Service Agent', role: 'Configured services & estimates' },
  { key: 'enquiry', label: 'Enquiry Agent', role: 'Service enquiry intake' },
  { key: 'booking', label: 'Booking Agent', role: 'Booking proposal intake' },
  { key: 'complaint', label: 'Complaint Agent', role: 'Complaint intake & tracking' },
] as const

type AgentKey = (typeof AGENT_ROSTER)[number]['key']

function AgentIcon({ agentName }: { agentName: string }) {
  switch (agentName) {
    case 'supervisor':
      return <Bot size={18} aria-hidden="true" />
    case 'faq':
      return <HelpCircle size={18} aria-hidden="true" />
    case 'service':
      return <Wrench size={18} aria-hidden="true" />
    case 'enquiry':
      return <MessageSquareText size={18} aria-hidden="true" />
    case 'booking':
      return <CalendarCheck size={18} aria-hidden="true" />
    case 'complaint':
      return <ShieldAlert size={18} aria-hidden="true" />
    default:
      return <Bot size={18} aria-hidden="true" />
  }
}

function agentDisplayName(agentName: string): string {
  return AGENT_ROSTER.find((item) => item.key === agentName)?.label ?? agentName
}

export function AgentActivitySection({ onUnauthorized }: { onUnauthorized: () => void }) {
  const load = useCallback(() => ownerApi.activity(), [])
  const { data, isLoading, error, refresh } = useOwnerResource(load, onUnauthorized)
  const [selectedAgent, setSelectedAgent] = useState<'all' | AgentKey>('all')

  const records = data ?? []
  const filtered =
    selectedAgent === 'all'
      ? records
      : records.filter((item) => item.agent_name === selectedAgent)

  return (
    <>
      <SectionIntro
        title="Agent activity"
        description="Live execution records from the owner activity API. Customer messages and contact details are not included."
        action={
          <button className="owner-button owner-button-subtle" type="button" onClick={() => void refresh()}>
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
        }
      />

      {!isLoading && !error && (
        <section className="owner-agent-roster" aria-label="AI agent roster">
          {AGENT_ROSTER.map((agent) => {
            const agentRecords = records.filter((item) => item.agent_name === agent.key)
            const latest = agentRecords[0]
            return (
              <button
                key={agent.key}
                type="button"
                className={`owner-agent-card ${selectedAgent === agent.key ? 'active' : ''}`}
                aria-pressed={selectedAgent === agent.key}
                onClick={() =>
                  setSelectedAgent((current) => (current === agent.key ? 'all' : agent.key))
                }
              >
                <div className="owner-agent-card-top">
                  <span className="owner-agent-icon">
                    <AgentIcon agentName={agent.key} />
                  </span>
                  <strong>{agent.label}</strong>
                </div>
                <small className="owner-agent-role">{agent.role}</small>
                <div className="owner-agent-meta">
                  <span>{agentRecords.length} recorded</span>
                  <small>
                    {latest ? formatDate(latest.created_at) : 'No recent activity'}
                  </small>
                </div>
              </button>
            )
          })}
        </section>
      )}

      {!isLoading && !error && records.length > 0 && (
        <div className="owner-agent-filters" role="group" aria-label="Filter activity by agent">
          <button
            type="button"
            className={`owner-filter-chip ${selectedAgent === 'all' ? 'active' : ''}`}
            aria-pressed={selectedAgent === 'all'}
            onClick={() => setSelectedAgent('all')}
          >
            All agents ({records.length})
          </button>
          {AGENT_ROSTER.map((agent) => (
            <button
              key={agent.key}
              type="button"
              className={`owner-filter-chip ${selectedAgent === agent.key ? 'active' : ''}`}
              aria-pressed={selectedAgent === agent.key}
              onClick={() => setSelectedAgent(agent.key)}
            >
              {agent.label}
            </button>
          ))}
        </div>
      )}

      {isLoading && <LoadingState label="Loading agent activity…" />}
      {error && <ErrorState message={error} onRetry={() => void refresh()} />}
      {!isLoading && !error && filtered.length === 0 && (
        <EmptyState>
          {records.length === 0
            ? 'No agent activity has been recorded.'
            : `No recent activity recorded for ${agentDisplayName(selectedAgent)}.`}
        </EmptyState>
      )}
      {!isLoading && !error && filtered.map((item: AgentActivity) => (
        <OwnerRecordCard
          key={item.id}
          title={agentDisplayName(item.agent_name)}
          reference={`Activity ${item.id.slice(0, 8)}`}
          status={item.execution_status}
        >
          <Detail label="Agent">
            <span className="owner-contact-item">
              <AgentIcon agentName={item.agent_name} />
              {agentDisplayName(item.agent_name)}
            </span>
          </Detail>
          <Detail label="Intent">{item.intent ?? 'Not recorded'}</Detail>
          <Detail label="Executed">{formatDate(item.created_at)}</Detail>
          <Detail label="Duration">
            {item.duration_ms === null ? 'Not recorded' : `${item.duration_ms} ms`}
          </Detail>
        </OwnerRecordCard>
      ))}
      <p className="owner-data-note">
        Showing up to the latest 50 execution records from GET /api/owner/agent-activity.
      </p>
    </>
  )
}
