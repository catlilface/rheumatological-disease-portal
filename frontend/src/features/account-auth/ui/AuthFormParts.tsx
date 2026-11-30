import { BffError } from '@shared/api/client'
import type { Principal } from '@shared/api/contracts'
import type { useBffCommand } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'

export function Credentials({
  registration = false,
}: {
  registration?: boolean
}) {
  return (
    <>
      <label className="account-auth__field">
        {t('cabinet.email')}
        <input
          name="email"
          type="email"
          autoComplete="username"
          maxLength={254}
          required
        />
      </label>
      <label className="account-auth__field">
        {t('cabinet.password')}
        <input
          name="password"
          type="password"
          autoComplete={registration ? 'new-password' : 'current-password'}
          minLength={registration ? 12 : undefined}
          maxLength={256}
          required
        />
      </label>
    </>
  )
}

function AuthError({ error }: { error: unknown }) {
  const code = error instanceof BffError ? error.code : undefined
  switch (code) {
    case 'INVALID_CREDENTIALS':
      return <p role="alert">{t('auth.invalidCredentials')}</p>
    case 'ACCOUNT_ALREADY_EXISTS':
      return <p role="alert">{t('auth.emailTaken')}</p>
    case 'VALIDATION_ERROR':
      return <p role="alert">{t('auth.invalidDetails')}</p>
    default:
      return <RequestStatus status="error" error={error} />
  }
}

export type AuthAction = ReturnType<typeof useBffCommand<Principal>>

export function AuthRequestStatus({ action }: { action: AuthAction }) {
  if (action.state.status === 'error')
    return <AuthError error={action.state.error} />
  return <RequestStatus {...action.state} />
}
