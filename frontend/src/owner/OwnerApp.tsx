import { useCallback, useEffect, useState } from 'react'
import {
  logoutOwner,
  OwnerApiError,
  restoreOwnerSession,
  type OwnerIdentity,
} from '../api/owner'
import { ErrorState, LoadingState } from '../components/OwnerFeedback'
import { OwnerDashboard } from './OwnerDashboard'
import { OwnerLogin } from './OwnerLogin'
import './owner.css'

type AuthState = 'loading' | 'authenticated' | 'unauthenticated' | 'error'

function isOwnerPath(path: string) {
  return path === '/owner' || path.startsWith('/owner/')
}

export function OwnerApp() {
  const [owner, setOwner] = useState<OwnerIdentity | null>(null)
  const [authState, setAuthState] = useState<AuthState>('loading')
  const [authError, setAuthError] = useState<string | null>(null)
  const [path, setPath] = useState(window.location.pathname)
  const [sessionAttempt, setSessionAttempt] = useState(0)

  const navigate = useCallback((nextPath: string, replace = false) => {
    if (replace) {
      window.history.replaceState(null, '', nextPath)
    } else {
      window.history.pushState(null, '', nextPath)
    }
    setPath(nextPath)
  }, [])

  const requireLogin = useCallback(() => {
    setOwner(null)
    setAuthState('unauthenticated')
    setAuthError(null)
    navigate('/owner/login', true)
  }, [navigate])

  useEffect(() => {
    let active = true
    restoreOwnerSession()
      .then((currentOwner) => {
        if (!active) return
        setOwner(currentOwner)
        setAuthState('authenticated')
        if (window.location.pathname === '/owner/login') {
          navigate('/owner', true)
        }
      })
      .catch((error: unknown) => {
        if (!active) return
        setOwner(null)
        if (error instanceof OwnerApiError && error.status === 401) {
          setAuthState('unauthenticated')
          if (window.location.pathname !== '/owner/login') {
            navigate('/owner/login', true)
          }
        } else {
          setAuthError(error instanceof Error ? error.message : 'Session check failed.')
          setAuthState('error')
        }
      })

    function handlePopState() {
      const nextPath = window.location.pathname
      setPath(isOwnerPath(nextPath) ? nextPath : '/owner')
      if (!isOwnerPath(nextPath)) navigate('/owner', true)
    }
    window.addEventListener('popstate', handlePopState)
    return () => {
      active = false
      window.removeEventListener('popstate', handlePopState)
    }
  }, [navigate, sessionAttempt])

  function authenticated(currentOwner: OwnerIdentity) {
    setOwner(currentOwner)
    setAuthState('authenticated')
    setAuthError(null)
    navigate('/owner', true)
  }

  async function logout() {
    try {
      await logoutOwner()
      requireLogin()
    } catch (error) {
      if (error instanceof OwnerApiError && error.status === 401) {
        requireLogin()
        return
      }

      setAuthError(error instanceof Error ? error.message : 'Could not log out.')
    }
  }

  function retryRestore() {
    setAuthError(null)
    setAuthState('loading')
    setSessionAttempt((attempt) => attempt + 1)
  }

  if (authState === 'loading') {
    return <main className="owner-auth-state"><LoadingState label="Checking your owner session…" /></main>
  }

  if (authState === 'error') {
    return (
      <main className="owner-auth-state owner-auth-error">
        <ErrorState message={authError ?? 'Could not verify your session.'} onRetry={retryRestore} />
        <button className="owner-button owner-button-subtle" type="button" onClick={requireLogin}>
          Go to sign in
        </button>
      </main>
    )
  }

  if (authState === 'unauthenticated' || !owner) {
    return <OwnerLogin onAuthenticated={authenticated} />
  }

  return (
    <OwnerDashboard
      owner={owner}
      path={path}
      onNavigate={navigate}
      onLogout={() => void logout()}
      onUnauthorized={requireLogin}
      logoutError={authError}
    />
  )
}
