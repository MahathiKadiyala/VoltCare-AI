import type { ReactNode } from 'react'
import { Mail, Phone, User } from 'lucide-react'

export function SectionIntro({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="owner-section-intro">
      <div>
        <p className="owner-eyebrow">OPERATIONS</p>
        <h2>{title}</h2>
        <p className="owner-section-description">{description}</p>
      </div>
      {action}
    </div>
  )
}

export function OwnerPanel({
  title,
  action,
  children,
}: {
  title: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="owner-panel">
      <div className="owner-panel-header">
        <h3>{title}</h3>
        {action}
      </div>
      {children}
    </section>
  )
}

export function OwnerRecordCard({
  title,
  reference,
  status,
  children,
  actions,
}: {
  title: string
  reference: string
  status: string
  children: ReactNode
  actions?: ReactNode
}) {
  return (
    <article className="owner-record-card">
      <div className="owner-record-heading">
        <div>
          <h3>{title}</h3>
          <span className="owner-reference">{reference}</span>
        </div>
        <StatusPill status={status} />
      </div>
      <div className="owner-record-details">{children}</div>
      {actions && <div className="owner-record-actions">{actions}</div>}
    </article>
  )
}

export function StatusPill({ status }: { status: string }) {
  const className = status.toLowerCase().replace(/[^a-z0-9]+/g, '-')
  return <span className={`owner-status status-${className}`}>{status.replaceAll('_', ' ')}</span>
}

export function Detail({
  label,
  children,
}: {
  label: string
  children: ReactNode
}) {
  return (
    <div className="owner-detail">
      <span>{label}</span>
      <strong>{children || '—'}</strong>
    </div>
  )
}

export function ContactDetails({
  name,
  phone,
  email,
}: {
  name: string
  phone: string
  email?: string | null
}) {
  return (
    <div className="owner-contact">
      <strong className="owner-contact-item">
        <User size={16} aria-hidden="true" />
        {name}
      </strong>
      <a className="owner-contact-item" href={`tel:${phone}`}>
        <Phone size={15} aria-hidden="true" />
        {phone}
      </a>
      {email && (
        <a className="owner-contact-item" href={`mailto:${email}`}>
          <Mail size={15} aria-hidden="true" />
          {email}
        </a>
      )}
    </div>
  )
}

