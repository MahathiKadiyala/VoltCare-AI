import { useState, type FormEvent } from 'react'
import { ArrowLeft, Lock, Zap } from 'lucide-react'
import { loginOwner, type OwnerIdentity } from '../api/owner'

export function OwnerLogin({
  onAuthenticated,
}: {
  onAuthenticated: (owner: OwnerIdentity) => void
}) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isSubmitting) return
    setIsSubmitting(true)
    setError(null)
    try {
      const owner = await loginOwner(email.trim(), password)
      setPassword('')
      onAuthenticated(owner)
    } catch (loginError) {
      setError(
        loginError instanceof Error
          ? loginError.message
          : 'Sign-in failed. Check your connection and try again.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <main className="owner-login-shell">
      <a className="owner-brand owner-login-brand" href="/" aria-label="VoltCare AI home">
        <span className="owner-brand-icon" aria-hidden="true">
          <Zap size={20} strokeWidth={2.25} />
        </span>
        <span><strong>VoltCare <em>AI</em></strong><small>Automate. Manage. Grow.</small></span>
      </a>
      <section className="owner-login-card">
        <span className="owner-login-kicker">OWNER PORTAL</span>
        <h1>Welcome back</h1>
        <p>Sign in to manage your service centre operations.</p>
        <form onSubmit={submit}>
          <label htmlFor="owner-email">Email address</label>
          <input
            id="owner-email"
            type="email"
            autoComplete="username"
            maxLength={254}
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            disabled={isSubmitting}
          />
          <label htmlFor="owner-password">Password</label>
          <input
            id="owner-password"
            type="password"
            autoComplete="current-password"
            maxLength={128}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            disabled={isSubmitting}
          />
          {error && <div className="owner-form-error" role="alert">{error}</div>}
          <button
            className="owner-button owner-button-primary owner-login-submit"
            type="submit"
            disabled={isSubmitting}
          >
            <Lock size={16} aria-hidden="true" />
            {isSubmitting ? 'Signing in…' : 'Sign in securely'}
          </button>
        </form>
        <div className="owner-login-security">
          Your session is managed securely by VoltCare AI. No owner registration is available here.
        </div>
      </section>
      <a className="owner-back-link" href="/">
        <ArrowLeft size={16} aria-hidden="true" />
        Back to customer AI agent
      </a>
    </main>
  )
}
