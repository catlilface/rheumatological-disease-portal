import { useState, type ReactNode } from 'react'
import { bff, type Command } from '@shared/api/client'
import { useBffCommand } from '@shared/api/useBff'
import type { Operation } from '@shared/api/contracts'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { Dialog } from '@shared/ui/Dialog'

export function ActionForm({
  children,
  label,
  submit,
  done,
  onError,
  buttonLabel = t('community.send'),
  successMessage = t('community.received'),
  onBusyChange,
  finishOnSuccess = false,
}: {
  children: ReactNode
  label: string
  submit: (data: FormData) => Command<Operation>
  done?: () => void
  onError?: (error: unknown, signal: AbortSignal) => Promise<void>
  buttonLabel?: string
  successMessage?: string
  onBusyChange?: (busy: boolean) => void
  finishOnSuccess?: boolean
}) {
  const action = useBffCommand<Operation>()
  return (
    <form
      className="portal-flow message-action"
      onSubmit={(event) => {
        event.preventDefault()
        if (action.busy || action.retryable) return
        const form = event.currentTarget
        const data = new FormData(form)
        const reasonField = form.elements.namedItem('reason')
        if (reasonField instanceof HTMLTextAreaElement) {
          const reason = reasonField.value.trim()
          if (!reason && reasonField.required) {
            reasonField.focus()
            return
          }
          data.set('reason', reason)
        }
        const task = submit(data)
        void action.run(async (signal, pending) => {
          onBusyChange?.(true)
          try {
            const op = await task(signal, pending)
            signal.throwIfAborted()
            form.reset()
            done?.()
            return op
          } catch (error) {
            if (!signal.aborted) await onError?.(error, signal)
            throw error
          } finally {
            if (!signal.aborted) onBusyChange?.(false)
          }
        })
      }}
    >
      {(!finishOnSuccess || action.state.status !== 'success') && (
        <fieldset disabled={action.busy || action.retryable}>
          <legend>{label}</legend>
          {children}
          <button type="submit">{buttonLabel}</button>
        </fieldset>
      )}
      <RequestStatus
        {...action.state}
        onRetry={action.retryable ? action.retry : undefined}
      />
      {action.state.status === 'success' && successMessage && (
        <p role="status">{successMessage}</p>
      )}
    </form>
  )
}

export function ModerationReason({ required = true }: { required?: boolean }) {
  return (
    <label>
      {t(required ? 'community.reason' : 'community.optionalReason')}
      <textarea
        name="reason"
        maxLength={500}
        required={required}
        onInput={(event) => {
          const field = event.currentTarget
          field.setCustomValidity(
            required && !field.value.trim()
              ? t('community.reasonRequired')
              : '',
          )
        }}
      />
    </label>
  )
}

export function MessageActionDialog({
  label,
  onDismiss,
  submit,
  done,
  buttonLabel,
  children,
}: {
  label: string
  onDismiss: () => void
  submit: (data: FormData) => Command<Operation>
  done?: () => void
  buttonLabel?: string
  children?: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  return (
    <Dialog title={label} onDismiss={onDismiss} busy={busy}>
      <ActionForm
        label={label}
        submit={submit}
        done={done}
        buttonLabel={buttonLabel}
        onBusyChange={setBusy}
        finishOnSuccess
      >
        {children}
        <ModerationReason />
      </ActionForm>
    </Dialog>
  )
}

type DeleteMessageTarget = {
  topic: string
  postId?: string
  session: string
  done: () => void
}

export function DeleteMessageDialog({
  topic,
  postId,
  session,
  done,
  onDismiss,
}: DeleteMessageTarget & { onDismiss: () => void }) {
  const label = postId ? t('community.deletePost') : t('community.deleteTopic')
  return (
    <MessageActionDialog
      label={label}
      onDismiss={onDismiss}
      buttonLabel={t('community.confirmDelete')}
      submit={(data) =>
        bff.deleteMessage(topic, postId, String(data.get('reason')), session)
      }
      done={() => {
        onDismiss()
        done()
      }}
    >
      {!postId && <p>{t('community.deleteTopicNotice')}</p>}
    </MessageActionDialog>
  )
}

export function DeleteMessage(props: DeleteMessageTarget) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        className="work-quiet-button"
        type="button"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        {t(props.postId ? 'community.deletePost' : 'community.deleteTopic')}
      </button>
      {open && (
        <DeleteMessageDialog {...props} onDismiss={() => setOpen(false)} />
      )}
    </>
  )
}
