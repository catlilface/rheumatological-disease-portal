import './cabinet.css'
import { Link } from 'react-router'
import { adminPath } from '@shared/adminRoute'
import { AccountDirectory } from './AccountDirectory'
import { SiteSettings } from './SiteSettings'
import { SurveyPublication } from './SurveyPublication'
import { useEffect, useState, type ReactNode } from 'react'
import { AccountAuth, AccountAuthSkeleton } from '@features'
import { bff, BffError } from '@shared/api/client'
import type { Principal } from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { onSessionChange } from '@shared/api/sessionChange'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { t } from '@shared/i18n'
import { CreateReport } from '../../features/reports/Reports'
import { PatientData } from './PatientData'
import { EditorialDesk } from './EditorialDesk'

function MedicalConsent({ session }: { session: string }) {
  const policy = useBffQuery(bff.medicalDataPolicy)
  const action = useBffCommand<void>()
  const [policyChanged, setPolicyChanged] = useState(false)

  async function submit(version: string) {
    let stale = false
    await action.run(async (signal) => {
      try {
        await bff.acceptMedicalConsent(session, version, signal)
      } catch (error) {
        if (
          !(error instanceof BffError) ||
          error.code !== 'CONSENT_VERSION_MISMATCH'
        )
          throw error
        if (signal.aborted) return
        stale = true
        setPolicyChanged(true)
        policy.reload()
      }
    }, false)
    if (stale) action.reset()
  }

  return (
    <>
      <h2>{t('cabinet.medicalConsent')}</h2>
      <p>{t('cabinet.consentRequired')}</p>
      {policyChanged && <p role="status">{t('auth.consentChanged')}</p>}
      {policy.state.status === 'success' ? (
        <form
          className="portal-flow"
          onSubmit={(event) => {
            event.preventDefault()
            if (policy.state.status === 'success') {
              void submit(policy.state.data.version)
            }
          }}
        >
          <p>{policy.state.data.text}</p>
          <a href={policy.state.data.document_url}>
            {t('cabinet.consentDocument')}
          </a>
          <label>
            <input type="checkbox" required /> {t('cabinet.acceptConsent')}
          </label>
          <button disabled={action.busy}>{t('cabinet.saveConsent')}</button>
        </form>
      ) : (
        <RequestStatus {...policy.state} onRetry={policy.reload} />
      )}
      <RequestStatus {...action.state} />
    </>
  )
}

function useCabinetSession() {
  const { state, reload } = useBffQuery(bff.principal)
  const session = state.status === 'success' ? state.data.session_id : undefined
  const consent =
    state.status === 'success' ? state.data.has_medical_consent : undefined
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    // On resume, catch cookie changes made without a broadcast. Keep same-session drafts.
    function revalidate() {
      if (document.visibilityState === 'hidden') return
      void bff.principal(signal).then(
        (current) => {
          if (
            !signal.aborted &&
            (session !== current.session_id ||
              consent !== current.has_medical_consent)
          )
            reload()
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
  }, [session, consent, reload])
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

function RoleForm({ session }: { session: string }) {
  const action = useBffCommand<void>()
  return (
    <form
      className="cabinet-form"
      aria-labelledby="roles-title"
      onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        void action.run(
          (signal) =>
            bff.setRole(
              session,
              String(data.get('email')),
              String(data.get('role')),
              signal,
            ),
          false,
        )
      }}
    >
      <h2 id="roles-title">Управление ролями</h2>
      <label>
        Email пользователя
        <input name="email" type="email" maxLength={254} required />
      </label>
      <label>
        Новая роль
        <select name="role" required defaultValue="">
          <option value="" disabled>
            Выберите роль
          </option>
          <option value="patient">Пациент</option>
          <option value="editor">Редактор</option>
          <option value="admin">Администратор</option>
        </select>
      </label>
      <p>После назначения пользователю потребуется войти заново.</p>
      <button disabled={action.busy}>Назначить роль</button>
      <RequestStatus {...action.state} />
      {action.state.status === 'success' && (
        <p role="status">Роль назначена.</p>
      )}
    </form>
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
      {principal.roles.includes('patient') && !principal.has_medical_consent ? (
        <MedicalConsent session={principal.session_id} />
      ) : principal.roles.includes('patient') ? (
        <>
          <CreateReport session={principal.session_id} />
          <PatientData
            key={principal.session_id}
            session={principal.session_id}
          />
        </>
      ) : principal.roles.includes('admin') ? (
        <Link to={adminPath()}>{t('nav.admin')}</Link>
      ) : principal.roles.includes('editor') ? (
        <EditorialDesk role="editor" session={principal.session_id} />
      ) : (
        <p>{t('cabinet.patientOnly')}</p>
      )}
      <RequestStatus {...action.state} />
    </CabinetFrame>
  )
}

export function AdminPage() {
  const { state, reload } = useCabinetSession()
  if (state.status === 'loading') return <AccountAuthSkeleton />
  if (needsAuthentication(state)) return <AccountAuth />
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  if (!state.data.roles.includes('admin'))
    return <p>Доступ только для администратора.</p>
  const session = state.data.session_id
  return (
    <section key={session} className="article portal-flow cabinet-page">
      <h1>{t('nav.admin')}</h1>
      <Link to="/cabinet">В личный кабинет</Link>
      <Link to="/moderation">Очередь модерации сообщества</Link>
      <AccountDirectory session={session} />
      <SiteSettings session={session} />
      <SurveyPublication session={session} />
      <RoleForm session={session} />
      <EditorialDesk role="admin" session={session} />
    </section>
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
