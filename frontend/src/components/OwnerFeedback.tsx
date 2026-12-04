import { useState, type FormEvent } from 'react'
import { AlertCircle, RefreshCw } from 'lucide-react'

export function LoadingState({ label = 'Loading records…' }: { label?: string }) {
  return (
    <div className="owner-feedback" role="status">
      <span className="owner-spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  )
}

export function EmptyState({ children }: { children: string }) {
  return <div className="owner-empty">{children}</div>
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string
  onRetry: () => void
}) {
  return (
    <div className="owner-error" role="alert">
      <span className="owner-error-text"><AlertCircle size={18} aria-hidden="true" /> {message}</span>
      <button className="owner-button owner-button-subtle" type="button" onClick={onRetry}>
        <RefreshCw size={16} aria-hidden="true" />
        Retry
      </button>
    </div>
  )
}

export interface ConfirmationRequest {
  title: string
  description: string
  confirmLabel: string
  onConfirm: (reason: string) => Promise<void>
}

export function ConfirmationDialog({
  request,
  onClose,
}: {
  request: ConfirmationRequest
  onClose: () => void
}) {
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setIsSubmitting(true)
    setError(null)
    try {
      await request.onConfirm(reason.trim())
      onClose()
    } catch (actionError) {
      setError(
        actionError instanceof Error
          ? actionError.message
          : 'The requested action could not be completed.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <div className="owner-dialog-backdrop" role="presentation">
      <section
        className="owner-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="owner-dialog-title"
      >
        <h2 id="owner-dialog-title">{request.title}</h2>
        <p>{request.description}</p>
        <form onSubmit={submit}>
          <label htmlFor="owner-action-reason">Reason (optional)</label>
          <textarea
            id="owner-action-reason"
            value={reason}
            maxLength={1000}
            rows={3}
            onChange={(event) => setReason(event.target.value)}
          />
          {error && <p className="owner-form-error" role="alert">{error}</p>}
          <div className="owner-dialog-actions">
            <button
              className="owner-button owner-button-subtle"
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
            <button className="owner-button owner-button-primary" type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Saving…' : request.confirmLabel}
            </button>
          </div>
        </form>
      </section>
    </div>
  )
}
