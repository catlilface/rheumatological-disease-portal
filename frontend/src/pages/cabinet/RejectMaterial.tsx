import { useState } from 'react'
import { Field } from '@shared/ui/Workspace'

export function RejectMaterial({
  reject,
}: {
  reject: (reason: string) => void
}) {
  const [reason, setReason] = useState('')
  return (
    <form
      className="work-form-grid"
      aria-label="Отклонение материала"
      onSubmit={(event) => {
        event.preventDefault()
        if (reason.trim()) reject(reason.trim())
      }}
    >
      <Field label="Причина отклонения">
        <textarea
          required
          maxLength={2000}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </Field>
      <button type="submit" disabled={!reason.trim()}>
        Отклонить материал
      </button>
    </form>
  )
}
