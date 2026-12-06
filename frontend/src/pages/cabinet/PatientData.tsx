import { useCallback, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { bff, type Command } from '@shared/api/client'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { resultRoute } from '@shared/routes'
import { RequestStatus } from '@shared/ui/RequestStatus'

import { PatientJournal } from './PatientJournal'
import {
  PatientPersonalInformation,
  type PersonalInformationDraft,
} from './PatientPersonalInformation'

export type Profile = Awaited<ReturnType<typeof bff.profile>>

export type ProfileAction = {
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
        String(fields.get('diagnosis')) || null,
        profile.reminders,
      ),
    )
  }

  return (
    <form className="cabinet-form" onSubmit={submit}>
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

function MedicationForm({
  session,
  busy,
  save,
  medicine,
}: ProfileAction & { medicine?: Profile['medications'][number] }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    save(
      bff.saveMedication(session, medicine?.medication_id ?? '', {
        name: String(fields.get('name')),
        dose_text: String(fields.get('dose')),
        local_times: String(fields.get('time'))
          .split(',')
          .map((t) => t.trim()),
        starts_on: String(fields.get('start')),
        ends_on: String(fields.get('end')) || undefined,
      }),
    )
  }

  return (
    <form className="cabinet-form" onSubmit={submit}>
      <label className="cabinet-field">
        {t('cabinet.drugName')}
        <input
          name="name"
          defaultValue={medicine?.regimen.name}
          maxLength={200}
          required
        />
      </label>
      <label className="cabinet-field">
        {t('cabinet.dose')}
        <input
          name="dose"
          defaultValue={medicine?.regimen.dose_text}
          maxLength={200}
          required
        />
      </label>
      <label className="cabinet-field">
        {t('cabinet.time')}
        (ЧЧ:ММ, через запятую)
        <input
          name="time"
          defaultValue={medicine?.regimen.local_times.join(', ')}
          placeholder="08:00, 20:00"
          required
        />
      </label>
      <label className="cabinet-field">
        {t('cabinet.start')}
        <input
          type="date"
          name="start"
          defaultValue={medicine?.regimen.starts_on}
          required
        />
      </label>
      <label>
        Последний день (необязательно)
        <input
          type="date"
          name="end"
          defaultValue={medicine?.regimen.ends_on}
        />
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
  const [editing, setEditing] = useState('')
  return (
    <section className="cabinet-section" aria-labelledby="cabinet-medications">
      <h2 id="cabinet-medications">{t('cabinet.medications')}</h2>
      {medications.length ? (
        <ul className="cabinet-list">
          {medications.map(({ medication_id, regimen }) => (
            <li key={medication_id}>
              <strong>{regimen.name}</strong>
              <span>{regimen.dose_text}</span>
              <button
                type="button"
                aria-expanded={editing === medication_id}
                onClick={() =>
                  setEditing(editing === medication_id ? '' : medication_id)
                }
              >
                Изменить схему
              </button>
              {editing === medication_id && (
                <div className="portal-flow cabinet-medication-controls">
                  <MedicationForm
                    {...action}
                    medicine={{ medication_id, regimen }}
                  />
                  <button
                    type="button"
                    disabled={action.busy}
                    onClick={() =>
                      action.save(
                        bff.stopMedication(action.session, medication_id),
                      )
                    }
                  >
                    Остановить расписание
                  </button>
                </div>
              )}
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
  return <PatientDataForSession key={session} session={session} />
}

function PatientDataForSession({ session }: { session: string }) {
  const [personalDraft, setPersonalDraft] = useState<PersonalInformationDraft>(
    {},
  )
  const profile = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.profile(session, signal),
      [session],
    ),
  )
  const change = useBffCommand<void>()
  const [refreshClinical, setRefreshClinical] = useState(false)
  const currentProfile =
    profile.state.status === 'success'
      ? profile.state.data
      : profile.state.status === 'loading'
        ? profile.previousData
        : undefined
  const [confirmWithdrawal, setConfirmWithdrawal] = useState(false)
  function save(task: Command<unknown>, refresh = true) {
    void change.run(async (signal, pending) => {
      await task(signal, pending)
      setRefreshClinical(refresh)
      profile.reload()
    })
  }
  const action = { session, busy: change.busy, save }

  return (
    <>
      {currentProfile ? (
        <div className="cabinet-sections">
          <section
            className="cabinet-section"
            aria-labelledby="cabinet-profile"
          >
            <h2 id="cabinet-profile">{t('cabinet.profile')}</h2>
            {currentProfile.completed ? (
              <div className="cabinet-profile">
                <strong>{currentProfile.name}</strong>
                {currentProfile.diagnosis && <p>{currentProfile.diagnosis}</p>}
              </div>
            ) : (
              <ProfileForm profile={currentProfile} {...action} />
            )}
          </section>
          <PatientPersonalInformation
            profile={currentProfile}
            draft={personalDraft}
            setDraft={setPersonalDraft}
            {...action}
            save={(task) => save(task, false)}
          />
          {refreshClinical && profile.state.status === 'loading' ? (
            <RequestStatus {...profile.state} />
          ) : (
            <>
              <Medications
                medications={currentProfile.medications}
                {...action}
              />
              <PatientJournal {...action} profile={currentProfile} />
            </>
          )}
          <section
            className="cabinet-section cabinet-consent"
            aria-label="Медицинское согласие"
          >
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
