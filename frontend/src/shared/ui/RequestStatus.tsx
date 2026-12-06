import { BffError } from '@shared/api/client'
import { t } from '@shared/i18n'
import { LoadingState } from './Workspace'

const messages = new Map([
  ['PUBLICATION_BANNED', t('api.publicationBanned')],
  ['PROTECTED_ACCOUNT', t('api.protectedAccount')],
  ['EMAIL_ALREADY_EXISTS', t('cabinet.emailTaken')],
  ['SNILS_ALREADY_EXISTS', t('cabinet.snilsTaken')],
  ['INVALID_SNILS', t('cabinet.snilsFormat')],
  ['SESSION_REQUIRED', t('api.sessionRequired')],
  ['CONSENT_REQUIRED', t('api.consentRequired')],
  ['NOT_FOUND', t('api.notFound')],
  ['SCREENING_STAFF_SESSION', t('screening.staffSession')],
  ['SESSION_VERSION_CONFLICT', t('api.versionConflict')],
  ['DISCLAIMER_VERSION_MISMATCH', t('api.disclaimerChanged')],
])

export function RequestStatus({
  status,
  error,
  errorMessage,
  onRetry,
}: {
  status: 'idle' | 'loading' | 'pending' | 'success' | 'error'
  error?: unknown
  errorMessage?: string
  onRetry?: () => void
}) {
  if (status === 'loading') return <LoadingState compact />
  if (status === 'pending')
    return <LoadingState compact>{t('api.pending')}</LoadingState>
  if (status !== 'error') return null
  const message =
    (error instanceof BffError ? messages.get(error.code) : undefined) ??
    errorMessage ??
    t('api.error')
  return (
    <div className="request-status">
      <p role="alert">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          {t('api.retry')}
        </button>
      )}
    </div>
  )
}
