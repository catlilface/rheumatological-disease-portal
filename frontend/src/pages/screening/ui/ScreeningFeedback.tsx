import { t, type MessageKey } from '@shared/i18n'
import { Skeleton } from '@shared/ui/Skeleton'
import './screening-feedback.css'

export function ScreeningAction({
  label,
  busyLabel,
  busy,
  disabled,
  onClick,
}: {
  label: MessageKey
  busyLabel: MessageKey
  busy: boolean
  disabled: boolean
  onClick: () => void
}) {
  return (
    <div>
      <button
        className="screening-action"
        type="button"
        aria-busy={busy}
        disabled={disabled}
        onClick={onClick}
      >
        <span aria-hidden={busy}>{t(label)}</span>
        <span aria-hidden={!busy}>
          <span className="screening-feedback__spinner" aria-hidden="true" />
          {t(busyLabel)}
        </span>
      </button>
      <span className="screening-feedback__sr-only" role="status">
        {busy && t(busyLabel)}
      </span>
    </div>
  )
}

export function ScreeningSkeleton({
  questionnaire = false,
}: {
  questionnaire?: boolean
}) {
  return (
    <div className="screening-skeleton" role="status">
      <span className="screening-feedback__sr-only">
        {t('screening.loading')}
      </span>
      {questionnaire ? (
        <>
          <Skeleton className="screening-skeleton__line" />
          <Skeleton className="screening-skeleton__card" />
          <Skeleton className="screening-skeleton__card" />
        </>
      ) : (
        <>
          <Skeleton className="screening-skeleton__line" />
          <Skeleton className="screening-skeleton__line screening-skeleton__line--short" />
          <Skeleton className="screening-skeleton__button" />
        </>
      )}
    </div>
  )
}
