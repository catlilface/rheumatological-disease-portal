import { BffError } from '@shared/api/client'
import { t } from '@shared/i18n'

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
  if (status === 'loading') return <p role="status">{t('api.loading')}</p>
  if (status === 'pending') return <p role="status">{t('api.pending')}</p>
  if (status !== 'error') return null
  const code = error instanceof BffError ? error.code : undefined
  // TODO: Замените вложенные тернарные операторы на «код ошибки — сообщение».
  const message =
    code === 'EMAIL_ALREADY_EXISTS'
      ? t('cabinet.emailTaken')
      : code === 'SNILS_ALREADY_EXISTS'
        ? t('cabinet.snilsTaken')
        : code === 'INVALID_SNILS'
          ? t('cabinet.snilsFormat')
          : code === 'SESSION_REQUIRED'
            ? t('api.sessionRequired')
            : code === 'CONSENT_REQUIRED'
              ? t('api.consentRequired')
              : code === 'NOT_FOUND'
                ? t('api.notFound')
                : code === 'SESSION_VERSION_CONFLICT'
                  ? t('api.versionConflict')
                  : code === 'DISCLAIMER_VERSION_MISMATCH'
                    ? t('api.disclaimerChanged')
                    : (errorMessage ?? t('api.error'))
  return (
    <div>
      <p role="alert">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          {t('api.retry')}
        </button>
      )}
    </div>
  )
}
