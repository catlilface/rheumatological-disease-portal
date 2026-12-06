import { useCallback, useEffect, useRef, useState } from 'react'
import { bff } from './client'
import type { Principal } from './contracts'
import { onSessionChange } from './sessionChange'
import { useBffQuery } from './useBff'

export function usePortalPrincipal() {
  const { state, reload } = useBffQuery(bff.principal)
  const principal = state.status === 'success' ? state.data : undefined
  const [checked, setChecked] = useState<{
    original: Principal
    principal: Principal
  }>()
  const sequence = useRef(0)
  const loading = state.status === 'loading'
  const revalidate = useCallback(
    async (signal: AbortSignal) => {
      const request = ++sequence.current
      try {
        const current = await bff.principal(signal)
        if (signal.aborted || request !== sequence.current) return
        if (
          current.session_id !== principal?.session_id ||
          current.kind !== principal.kind ||
          current.roles.join() !== principal.roles.join()
        ) {
          reload()
        } else {
          setChecked({ original: principal, principal: current })
          return current.publication_restriction
        }
      } catch {
        if (!signal.aborted && request === sequence.current && principal)
          reload()
      }
    },
    [principal, reload],
  )

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    // Keep same-session forms mounted when access has not changed.
    function checkSession() {
      if (!loading && document.visibilityState !== 'hidden')
        void revalidate(signal)
    }
    window.addEventListener('focus', checkSession, { signal })
    window.addEventListener('pageshow', checkSession, { signal })
    document.addEventListener('visibilitychange', checkSession, { signal })
    const unsubscribe = onSessionChange(reload)
    return () => {
      controller.abort()
      unsubscribe()
    }
  }, [loading, reload, revalidate])

  return {
    state:
      state.status === 'success' && checked?.original === state.data
        ? { ...state, data: checked.principal }
        : state,
    reload,
    revalidate,
  }
}
