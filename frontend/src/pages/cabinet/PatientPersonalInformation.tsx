import {
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type FormEvent,
  type SetStateAction,
} from 'react'
import { bff } from '@shared/api/client'
import { t } from '@shared/i18n'
import type { Profile, ProfileAction } from './PatientData'

const fields = ['first_name', 'last_name', 'email', 'snils'] as const
const loginEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
type Field = (typeof fields)[number]
export type PersonalInformationDraft = Partial<Record<Field, string>>

function formatted(value: string) {
  return /^[0-9]{11}$/.test(value)
    ? `${value.slice(0, 3)}-${value.slice(3, 6)}-${value.slice(6, 9)} ${value.slice(9)}`
    : value
}

export function PatientPersonalInformation({
  profile,
  draft,
  setDraft,
  session,
  busy,
  save,
}: ProfileAction & {
  profile: Pick<Profile, Field>
  draft: PersonalInformationDraft
  setDraft: Dispatch<SetStateAction<PersonalInformationDraft>>
}) {
  const [error, setError] = useState('')
  const previousProfile = useRef<typeof profile | undefined>(undefined)
  // Refetches may update untouched fields. A confirmed persisted value stops
  // being a draft; edits made while a command was pending remain untouched.
  useEffect(() => {
    const refreshed = fields.filter(
      (field) =>
        !previousProfile.current ||
        (previousProfile.current[field] ?? '') !== (profile[field] ?? ''),
    )
    previousProfile.current = profile
    if (refreshed.length)
      setDraft((current) => {
        const next = { ...current }
        for (const field of refreshed)
          if (next[field] === (profile[field] ?? '')) delete next[field]
        return next
      })
  }, [profile, setDraft])
  const value = (field: Field) => draft[field] ?? profile[field] ?? ''
  function edit(field: Field, next: string) {
    setDraft((current) => {
      const result = { ...current, [field]: next }
      if (!busy && next === (profile[field] ?? '')) delete result[field]
      return result
    })
    setError('')
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !event.currentTarget.checkValidity()) return
    const patch: Parameters<typeof bff.updatePersonalInformation>[1] = {}
    const normalized: PersonalInformationDraft = {}
    for (const field of fields) {
      if (draft[field] === undefined) continue
      const next =
        field === 'snils' ? formatted(value(field)) : value(field).trim()
      if (field !== 'snils' && !next) {
        setError(t('cabinet.personalInformationInvalid'))
        return
      }
      normalized[field] = next
      if (field === 'snils') patch.snils = next || null
      else patch[field] = next
    }
    if (!Object.keys(patch).length) return
    setDraft((current) => ({ ...current, ...normalized }))
    save(bff.updatePersonalInformation(session, patch))
  }
  return (
    <section
      className="cabinet-section"
      aria-labelledby="cabinet-personal-information"
    >
      <h2 id="cabinet-personal-information">
        {t('cabinet.personalInformation')}
      </h2>
      <form className="cabinet-form" onSubmit={submit}>
        {(['first_name', 'last_name', 'email'] as const).map((field) => (
          <label
            className={
              field === 'email'
                ? 'cabinet-field cabinet-field--wide'
                : 'cabinet-field'
            }
            key={field}
          >
            {t(
              field === 'first_name'
                ? 'cabinet.name'
                : field === 'last_name'
                  ? 'cabinet.lastName'
                  : 'cabinet.email',
            )}
            <input
              name={field}
              type={field === 'email' ? 'email' : 'text'}
              pattern={field === 'email' ? loginEmail.source : undefined}
              autoComplete={
                field === 'first_name'
                  ? 'given-name'
                  : field === 'last_name'
                    ? 'family-name'
                    : 'email'
              }
              maxLength={field === 'email' ? 254 : 120}
              value={value(field)}
              required={draft[field] !== undefined}
              aria-describedby={
                field === 'email'
                  ? profile.email
                    ? 'patient-email-help'
                    : 'patient-email-help patient-email-unknown'
                  : undefined
              }
              onChange={(event) => edit(field, event.target.value)}
              onInvalid={(event) => {
                event.preventDefault()
                setError(t('cabinet.personalInformationInvalid'))
              }}
            />
          </label>
        ))}
        <p id="patient-email-help">{t('cabinet.emailHelp')}</p>
        {!profile.email && (
          <p id="patient-email-unknown">{t('cabinet.emailUnknown')}</p>
        )}
        <label className="cabinet-field cabinet-field--wide">
          {t('cabinet.snils')}
          <input
            name="snils"
            autoComplete="off"
            inputMode="numeric"
            pattern="[0-9]{11}|[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}"
            placeholder="XXX-XXX-XXX XX"
            value={value('snils')}
            aria-invalid={error === t('cabinet.snilsFormat') ? true : undefined}
            aria-describedby={
              error
                ? 'patient-snils-help patient-personal-error'
                : 'patient-snils-help'
            }
            onChange={(event) => edit('snils', event.target.value)}
            onBlur={() => {
              if (draft.snils !== undefined)
                edit('snils', formatted(value('snils')))
            }}
            onInvalid={(event) => {
              event.preventDefault()
              setError(t('cabinet.snilsFormat'))
            }}
          />
        </label>
        <p id="patient-snils-help">{t('cabinet.snilsHelp')}</p>
        {error && (
          <p id="patient-personal-error" role="alert">
            {error}
          </p>
        )}
        <button
          className="cabinet-form__submit"
          type="submit"
          disabled={busy || !Object.keys(draft).length}
        >
          {t('cabinet.savePersonalInformation')}
        </button>
      </form>
    </section>
  )
}
