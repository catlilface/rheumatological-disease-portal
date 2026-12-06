import { useState } from 'react'
import { bff } from '@shared/api/client'
import type { PublicationRestriction } from '@shared/api/contracts'
import { useBffCommand } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { Dialog } from '@shared/ui/Dialog'
import { ModerationReason } from './MessageActions'

export function PublicationRestrictionNotice({
  restriction,
}: {
  restriction?: PublicationRestriction
}) {
  return (
    <p role="alert">
      {t('api.publicationBanned')}
      {restriction?.active &&
        ` ${t('community.reason')}: ${restriction.reason}`}
    </p>
  )
}

const banLabel = 'Запретить публикации'
const liftLabel = 'Снять запрет публикаций'

/**
 * Bans or lifts a ban on an author's publications. When the current state is
 * unknown (as in the moderation queue), both actions are offered.
 */
export function PublicationRestrictionForm({
  session,
  author,
  current,
  onSaved,
}: {
  session: string
  author: string
  current?: PublicationRestriction
  onSaved?: (saved: PublicationRestriction) => void
}) {
  const [update, setUpdate] = useState<{
    previous?: PublicationRestriction
    saved: PublicationRestriction
  }>()
  const restriction =
    update && update.previous === current ? update.saved : current
  const action = useBffCommand<PublicationRestriction>()
  // The state the dialog is about to set: true bans, false lifts the ban.
  const [target, setTarget] = useState<boolean>()
  const choices =
    restriction === undefined ? [true, false] : [!restriction.active]
  const label = target ? banLabel : liftLabel
  return (
    <div className="work-stack publication-restriction">
      {restriction && (
        <p>
          {restriction.active
            ? `Публикации запрещены. Причина: ${restriction.reason}`
            : 'Публикации разрешены.'}
        </p>
      )}
      <div className="work-actions">
        {choices.map((choice) => (
          <button
            key={String(choice)}
            className="work-quiet-button"
            type="button"
            aria-haspopup="dialog"
            onClick={() => {
              action.reset()
              setTarget(choice)
            }}
          >
            {choice ? banLabel : liftLabel}
          </button>
        ))}
      </div>
      {target !== undefined && (
        <Dialog
          title={label}
          onDismiss={() => setTarget(undefined)}
          busy={action.busy}
        >
          <form
            className="portal-flow"
            onSubmit={(event) => {
              event.preventDefault()
              if (action.busy || action.retryable) return
              const form = event.currentTarget
              const reason = String(new FormData(form).get('reason')).trim()
              if (!reason) return
              const task = bff.setPublicationRestriction(
                session,
                author,
                target,
                reason,
              )
              void action.run(async (signal, pending) => {
                const saved = await task(signal, pending)
                signal.throwIfAborted()
                form.reset()
                setUpdate({ previous: current, saved })
                setTarget(undefined)
                onSaved?.(saved)
                return saved
              })
            }}
          >
            <fieldset disabled={action.busy || action.retryable}>
              <legend>{label}</legend>
              <ModerationReason />
              <button type="submit">Подтвердить</button>
            </fieldset>
            <RequestStatus
              {...action.state}
              onRetry={action.retryable ? action.retry : undefined}
            />
          </form>
        </Dialog>
      )}
      {action.state.status === 'success' && (
        <p role="status">
          {action.state.data.active ? 'Запрет установлен.' : 'Запрет снят.'}
        </p>
      )}
    </div>
  )
}
