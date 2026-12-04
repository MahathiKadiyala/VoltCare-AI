import { useCallback, useEffect, useState } from 'react'
import { OwnerApiError } from '../api/owner'

export function useOwnerResource<T>(
  load: () => Promise<T>,
  onUnauthorized: () => void,
) {
  const [data, setData] = useState<T | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const reportError = useCallback((loadError: unknown) => {
    if (loadError instanceof OwnerApiError && loadError.status === 401) {
      onUnauthorized()
    }
    setError(
      loadError instanceof Error
        ? loadError.message
        : 'Could not load this information.',
    )
  }, [onUnauthorized])

  const refresh = useCallback(async () => {
    setIsLoading(true)
    setError(null)
    try {
      setData(await load())
    } catch (loadError) {
      reportError(loadError)
    } finally {
      setIsLoading(false)
    }
  }, [load, reportError])

  useEffect(() => {
    let active = true
    load()
      .then((result) => {
        if (active) {
          setData(result)
          setError(null)
        }
      })
      .catch((loadError: unknown) => {
        if (active) reportError(loadError)
      })
      .finally(() => {
        if (active) setIsLoading(false)
      })
    return () => {
      active = false
    }
  }, [load, reportError])

  return { data, isLoading, error, refresh, setData }
}

export async function runOwnerAction<T>(
  action: () => Promise<T>,
  onUnauthorized: () => void,
): Promise<T> {
  try {
    return await action()
  } catch (error) {
    if (error instanceof OwnerApiError && error.status === 401) {
      onUnauthorized()
    }
    throw error
  }
}
