import { useId, useRef, useState, type FormEvent } from 'react'
import { bff, BffError } from '@shared/api/client'
import type { MedicalDataPolicy } from '@shared/api/contracts'
import { useBffQuery } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { AuthFieldsSkeleton } from './AuthFieldsSkeleton'
import {
  AuthRequestStatus,
  Credentials,
  type AuthAction,
} from './AuthFormParts'

function policyHref(documentUrl: string) {
  let url: URL
  try {
    url = new URL(documentUrl, window.location.origin)
  } catch {
    return undefined
  }
  if (
    url.origin === window.location.origin &&
    url.pathname.startsWith('/policy/')
  ) {
    return url.pathname + url.search + url.hash
  }
}

function RegistrationConsent({ policy }: { policy: MedicalDataPolicy }) {
  const href = policyHref(policy.document_url)
  return (
    <div className="account-auth__policy">
      <p>{policy.text}</p>
      {href && (
        <p>
          <a href={href} target="_blank" rel="noopener">
            {t('auth.policyDocument')}
          </a>
        </p>
      )}
      <label className="account-auth__consent">
        <input name="medicalConsent" type="checkbox" required />
        {t('auth.acceptConsent')}
      </label>
    </div>
  )
}

function RegistrationStatus({
  action,
  policyChanged,
  reload,
}: {
  action: AuthAction
  policyChanged: boolean
  reload: () => void
}) {
  if (policyChanged) {
    return (
      <div className="account-auth__form">
        <p role="alert">{t('auth.consentChanged')}</p>
        <button
          type="button"
          onClick={() => {
            if (action.reset()) reload()
          }}
        >
          {t('auth.reloadConsent')}
        </button>
      </div>
    )
  }
  return <AuthRequestStatus action={action} />
}

function RegistrationForm({
  policy,
  reload,
  action,
}: {
  policy: MedicalDataPolicy
  reload: () => void
  action: AuthAction
}) {
  const requestKey = useRef<string | undefined>(undefined)
  const [mismatch, setMismatch] = useState(false)
  const id = useId()
  const hintId = `${id}-password-hint`
  const errorId = `${id}-password-error`
  const error = action.state.status === 'error' ? action.state.error : undefined
  const policyChanged =
    error instanceof BffError && error.code === 'CONSENT_VERSION_MISMATCH'
  const disabled = action.busy || policyChanged

  function fieldsChanged(event: FormEvent<HTMLFormElement>) {
    if (!(event.target instanceof HTMLInputElement)) return
    switch (event.target.name) {
      case 'email':
        requestKey.current = undefined
        break
      case 'password':
        requestKey.current = undefined
        setMismatch(false)
        break
      case 'passwordConfirmation':
        setMismatch(false)
        break
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (disabled) return
    const data = new FormData(event.currentTarget)
    const password = String(data.get('password'))
    if (password !== data.get('passwordConfirmation')) {
      setMismatch(true)
      return
    }
    if (data.get('medicalConsent') !== 'on') return
    const key = (requestKey.current ??= crypto.randomUUID())
    void action.run(
      (signal) =>
        bff.registerPatient(
          String(data.get('email')),
          password,
          policy.version,
          key,
          signal,
        ),
      false,
    )
  }

  return (
    <form
      className="account-auth__form"
      onSubmit={submit}
      onInput={fieldsChanged}
    >
      <fieldset disabled={disabled} className="account-auth__fields">
        <legend className="account-auth__sr-only">
          {t('auth.createAccount')}
        </legend>
        <Credentials registration />
        <label className="account-auth__field">
          {t('auth.passwordConfirmation')}
          <input
            name="passwordConfirmation"
            type="password"
            autoComplete="new-password"
            maxLength={256}
            required
            aria-invalid={mismatch}
            aria-describedby={`${hintId} ${errorId}`}
          />
        </label>
        <p id={hintId}>{t('auth.passwordHint')}</p>
        {mismatch && (
          <p id={errorId} role="alert">
            {t('auth.passwordMismatch')}
          </p>
        )}
        <RegistrationConsent policy={policy} />
        <button type="submit">{t('auth.createAccount')}</button>
      </fieldset>
      <RegistrationStatus
        action={action}
        policyChanged={policyChanged}
        reload={reload}
      />
    </form>
  )
}

export function Registration({ action }: { action: AuthAction }) {
  const { state, reload } = useBffQuery(bff.medicalDataPolicy)
  if (state.status === 'loading') return <AuthFieldsSkeleton registration />

  return state.status === 'success' ? (
    <RegistrationForm policy={state.data} reload={reload} action={action} />
  ) : (
    <RequestStatus {...state} onRetry={reload} />
  )
}
