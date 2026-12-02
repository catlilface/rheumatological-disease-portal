import { useCallback, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { bff, type Command } from '@shared/api/client'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { resultRoute } from '@shared/routes'
import { RequestStatus } from '@shared/ui/RequestStatus'

type Profile = Awaited<ReturnType<typeof bff.profile>>

type ProfileAction = {
  session: string
  busy: boolean
  save: (task: Command<unknown>) => void
}

function ProfileForm({
  profile,
  session,
  busy,
  save,
}: ProfileAction & { profile: Profile }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    save(
      bff.finishProfile(
        session,
        String(fields.get('name')),
        String(fields.get('diagnosis')) || null,
        profile.reminders,
      ),
    )
  }

  return (
    <form className="cabinet-form" onSubmit={submit}>
      <label className="cabinet-field">
        {t('cabinet.name')}
        <input
          name="name"
          autoComplete="name"
          maxLength={120}
          defaultValue={profile.name}
          required
        />
      </label>
      <label className="cabinet-field">
        {t('cabinet.diagnosis')}
        <input
          name="diagnosis"
          maxLength={500}
          defaultValue={profile.diagnosis ?? ''}
        />
      </label>
      <button className="cabinet-form__submit" type="submit" disabled={busy}>
        {t('cabinet.save')}
      </button>
    </form>
  )
}

function MedicationForm({ session, busy, save }: ProfileAction) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    save(
      bff.addMedication(
        session,
        String(fields.get('name')),
        String(fields.get('dose')),
        String(fields.get('time')),
        String(fields.get('start')),
      ),
    )
  }

  return (
    <form className="cabinet-form" onSubmit={submit}>
      <label className="cabinet-field">
        {t('cabinet.drugName')}
        <input name="name" maxLength={200} required />
      </label>
      <label className="cabinet-field">
        {t('cabinet.dose')}
        <input name="dose" maxLength={200} required />
      </label>
      <label className="cabinet-field">
        {t('cabinet.time')}
        <input type="time" name="time" required />
      </label>
      <label className="cabinet-field">
        {t('cabinet.start')}
        <input type="date" name="start" required />
      </label>
      <button className="cabinet-form__submit" type="submit" disabled={busy}>
        {t('cabinet.saveDrug')}
      </button>
    </form>
  )
}

function Medications({
  medications,
  ...action
}: ProfileAction & { medications: Profile['medications'] }) {
  return (
    <section className="cabinet-section" aria-labelledby="cabinet-medications">
      <h2 id="cabinet-medications">{t('cabinet.medications')}</h2>
      {medications.length ? (
        <ul className="cabinet-list">
          {medications.map(({ medication_id, regimen }) => (
            <li key={medication_id}>
              <strong>{regimen.name}</strong>
              <span>{regimen.dose_text}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="cabinet-empty">{t('cabinet.noMeds')}</p>
      )}
      <details className="cabinet-medication-editor">
        <summary>{t('cabinet.addMedication')}</summary>
        <MedicationForm {...action} />
      </details>
    </section>
  )
}

function PatientHistory({ session }: { session: string }) {
  const [offset, setOffset] = useState(0)
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.history(session, offset, signal),
      [session, offset],
    ),
  )

  return (
    <section className="cabinet-section" aria-labelledby="cabinet-history">
      <h2 id="cabinet-history">{t('cabinet.history')}</h2>
      {state.status === 'success' ? (
        <HistoryList page={state.data} offset={offset} setOffset={setOffset} />
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
    </section>
  )
}

function HistoryList({
  page,
  offset,
  setOffset,
}: {
  page: Awaited<ReturnType<typeof bff.history>>
  offset: number
  setOffset: (offset: number) => void
}) {
  if (page.total === 0)
    return <p className="cabinet-empty">{t('cabinet.noResults')}</p>
  return (
    <>
      <ol className="cabinet-history-list" start={offset + 1}>
        {page.items.map((result, index) => (
          <li key={resultRoute(result)}>
            <Link to={resultRoute(result)}>
              {t('cabinet.result', {
                number: String(offset + index + 1),
                version: String(result.version),
              })}
            </Link>
          </li>
        ))}
      </ol>
      <div className="cabinet-pagination">
        {offset > 0 && (
          <button
            type="button"
            onClick={() => setOffset(Math.max(0, offset - page.limit))}
          >
            {t('library.previous')}
          </button>
        )}
        {offset + page.limit < page.total && (
          <button type="button" onClick={() => setOffset(offset + page.limit)}>
            {t('library.next')}
          </button>
        )}
      </div>
    </>
  )
}

export function PatientData({ session }: { session: string }) {
  const profile = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.profile(session, signal),
      [session],
    ),
  )
  const change = useBffCommand<void>()
  const [confirmWithdrawal, setConfirmWithdrawal] = useState(false)
  function save(task: Command<unknown>) {
    void change.run(async (signal, pending) => {
      await task(signal, pending)
      profile.reload()
    })
  }
  const action = { session, busy: change.busy, save }

  return (
    <>
      {profile.state.status === 'success' ? (
        <div className="cabinet-sections">
          <section
            className="cabinet-section"
            aria-labelledby="cabinet-profile"
          >
            <h2 id="cabinet-profile">{t('cabinet.profile')}</h2>
            {profile.state.data.completed ? (
              <div className="cabinet-profile">
                <strong>{profile.state.data.name}</strong>
                {profile.state.data.diagnosis && (
                  <p>{profile.state.data.diagnosis}</p>
                )}
              </div>
            ) : (
              <ProfileForm profile={profile.state.data} {...action} />
            )}
          </section>
          <Medications
            medications={profile.state.data.medications}
            {...action}
          />
          <section aria-label="Медицинское согласие">
            <p>
              После отзыва во всех ваших сессиях закроется доступ к медицинским
              данным кабинета и врачебным отчётам.
            </p>
            <label>
              <input
                type="checkbox"
                checked={confirmWithdrawal}
                disabled={change.busy}
                onChange={(event) => setConfirmWithdrawal(event.target.checked)}
              />
              Подтверждаю отзыв согласия на обработку медицинских данных
            </label>
            <button
              type="button"
              disabled={!confirmWithdrawal || change.busy}
              onClick={() =>
                void change.run(
                  (signal) => bff.withdrawConsent(session, signal),
                  false,
                )
              }
            >
              Отозвать согласие
            </button>
          </section>
        </div>
      ) : (
        <RequestStatus {...profile.state} onRetry={profile.reload} />
      )}
      <RequestStatus
        {...change.state}
        onRetry={change.retryable ? change.retry : undefined}
      />
      <PatientHistory session={session} />
    </>
  )
}
