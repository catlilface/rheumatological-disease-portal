import './cabinet.css'
import { useEffect, type ReactNode } from 'react'
import { AccountAuth, AccountAuthSkeleton } from '@features'
import { bff, BffError } from '@shared/api/client'
import type { Principal } from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { onSessionChange } from '@shared/api/sessionChange'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { t } from '@shared/i18n'
import { PatientData } from './PatientData'

function useCabinetSession() {
  const { state, reload } = useBffQuery(bff.principal)
  const session = state.status === 'success' ? state.data.session_id : undefined
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    // On resume, catch cookie changes made without a broadcast. Keep same-session drafts.
    function revalidate() {
      if (document.visibilityState === 'hidden') return
      void bff.principal(signal).then(
        (current) => {
          if (!signal.aborted && session !== current.session_id) reload()
        },
        () => {
          if (!signal.aborted && session !== undefined) reload()
        },
      )
    }
    window.addEventListener('focus', revalidate, { signal })
    window.addEventListener('pageshow', revalidate, { signal })
    document.addEventListener('visibilitychange', revalidate, { signal })
    const unsubscribe = onSessionChange(reload)
    return () => {
      controller.abort()
      unsubscribe()
    }
  }, [session, reload])
  return { state, reload }
}

function needsAuthentication(
  state: ReturnType<typeof useCabinetSession>['state'],
) {
  if (state.status === 'success') return state.data.kind === 'guest'
  return (
    state.status === 'error' &&
    state.error instanceof BffError &&
    state.error.code === 'SESSION_REQUIRED'
  )
}

function CabinetFrame({
  children,
  headerAction,
}: {
  children: ReactNode
  headerAction?: ReactNode
}) {
  return (
    <section className="article portal-flow cabinet-page">
      <div className="cabinet-header">
        <h1>{t('nav.cabinet')}</h1>
        {headerAction}
      </div>
      {children}
    </section>
  )
}

function SignedInCabinet({ principal }: { principal: Principal }) {
  const action = useBffCommand<void>()
  return (
    <CabinetFrame
      headerAction={
        <button
          className="cabinet-logout"
          type="button"
          disabled={action.busy}
          onClick={() =>
            void action.run((signal) =>
              bff.signOut(principal.session_id, signal),
            )
          }
        >
          {t('cabinet.logout')}
        </button>
      }
    >
      {principal.roles.includes('patient') ? (
        <PatientData
          key={principal.session_id}
          session={principal.session_id}
        />
      ) : (
        <p>{t('cabinet.patientOnly')}</p>
      )}
      <RequestStatus {...action.state} />
    </CabinetFrame>
  )
}

export function CabinetPage() {
  const { state, reload } = useCabinetSession()

  if (state.status === 'loading') return <AccountAuthSkeleton />
  if (needsAuthentication(state)) return <AccountAuth />
  if (state.status === 'success')
    return (
      <SignedInCabinet key={state.data.session_id} principal={state.data} />
    )

  return (
    <CabinetFrame>
      <RequestStatus {...state} onRetry={reload} />
    </CabinetFrame>
  )
}
