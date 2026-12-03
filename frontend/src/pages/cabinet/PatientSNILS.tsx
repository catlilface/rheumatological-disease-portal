import { useState, type FormEvent } from 'react'
import { bff } from '@shared/api/client'
import { t } from '@shared/i18n'
import type { ProfileAction } from './PatientData'

function formatted(value: string) {
  return /^[0-9]{11}$/.test(value)
    ? `${value.slice(0, 3)}-${value.slice(3, 6)}-${value.slice(6, 9)} ${value.slice(9)}`
    : value
}

export function PatientSNILS({
  snils,
  session,
  busy,
  save,
}: ProfileAction & { snils?: string | null }) {
  const [value, setValue] = useState(snils ?? '')
  const [error, setError] = useState('')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!event.currentTarget.checkValidity()) return
    const normalized = formatted(value)
    setValue(normalized)
    save(bff.updateSnils(session, normalized || null))
  }
  return (
    <form className="cabinet-form" onSubmit={submit}>
      <label className="cabinet-field">
        {t('cabinet.snils')}
        <input
          name="snils"
          autoComplete="off"
          inputMode="numeric"
          pattern="[0-9]{11}|[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}"
          placeholder="XXX-XXX-XXX XX"
          value={value}
          aria-invalid={error ? true : undefined}
          aria-describedby={
            error
              ? 'patient-snils-help patient-snils-error'
              : 'patient-snils-help'
          }
          onChange={(event) => {
            setValue(event.target.value)
            setError('')
          }}
          onBlur={() => setValue(formatted(value))}
          onInvalid={(event) => {
            event.preventDefault()
            setError(t('cabinet.snilsFormat'))
          }}
        />
      </label>
      <p id="patient-snils-help">{t('cabinet.snilsHelp')}</p>
      {error && (
        <p id="patient-snils-error" role="alert">
          {error}
        </p>
      )}
      <button className="cabinet-form__submit" type="submit" disabled={busy}>
        {t('cabinet.saveSnils')}
      </button>
    </form>
  )
}
