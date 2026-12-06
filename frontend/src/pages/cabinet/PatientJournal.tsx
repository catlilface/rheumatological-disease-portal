import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { bff } from '@shared/api/client'
import type { CabinetPage, DiaryEntry } from '@shared/api/contracts'
import { useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import type { Profile, ProfileAction } from './PatientData'

function JournalList<T>({
  session,
  load,
  render,
  live = false,
}: {
  live?: boolean
  session: string
  load: (
    session: string,
    offset: number,
    signal: AbortSignal,
  ) => Promise<CabinetPage<T>>
  render: (row: T) => ReactNode
}) {
  const [offset, setOffset] = useState(0)
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => load(session, offset, signal),
      [session, offset, load],
    ),
  )
  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') reload()
    }, 60000)
    return () => window.clearInterval(timer)
  }, [live, reload])
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const { items, total, limit } = state.data
  return (
    <>
      {items.length ? (
        <ul className="cabinet-list">{items.map(render)}</ul>
      ) : (
        <p>Записей нет.</p>
      )}
      <div className="cabinet-pagination">
        {offset > 0 && (
          <button onClick={() => setOffset(Math.max(0, offset - limit))}>
            Назад
          </button>
        )}
        {offset + limit < total && (
          <button onClick={() => setOffset(offset + limit)}>Далее</button>
        )}
        <button onClick={reload}>Обновить список</button>
      </div>
    </>
  )
}
const scales = [
  ['pain_vas', 'Боль', 10],
  ['stiffness_minutes', 'Скованность (минут)', 1440],
  ['swollen_joint_count', 'Число припухших суставов', undefined],
  ['tender_joint_count', 'Число болезненных суставов', undefined],
  ['fatigue', 'Усталость', 10],
] as const
function DiaryForm({
  session,
  busy,
  save,
  entry,
}: ProfileAction & { entry?: DiaryEntry }) {
  return (
    <form
      className="cabinet-form"
      onSubmit={(e) => {
        e.preventDefault()
        const f = new FormData(e.currentTarget)
        const n = (key: string) => Number(f.get(key))
        save(
          bff.saveDiary(session, entry?.entry_id ?? '', {
            entry_date: String(f.get('entry_date')),
            pain_vas: n('pain_vas'),
            stiffness_minutes: n('stiffness_minutes'),
            swollen_joint_count: n('swollen_joint_count'),
            tender_joint_count: n('tender_joint_count'),
            fatigue: n('fatigue'),
            flare: f.has('flare'),
            notes: String(f.get('notes')) || undefined,
          }),
        )
      }}
    >
      <label>
        Дата записи
        <input
          name="entry_date"
          type="date"
          defaultValue={entry?.data.entry_date}
          required
        />
      </label>
      {scales.map(([key, label, max]) => (
        <label key={key}>
          {label}
          <input
            type="number"
            min="0"
            max={max}
            name={key}
            defaultValue={entry?.data[key]}
            required
          />
        </label>
      ))}
      <label>
        <input
          type="checkbox"
          name="flare"
          defaultChecked={entry?.data.flare}
        />
        Обострение
      </label>
      <label className="cabinet-field--wide">
        Заметки
        <textarea
          name="notes"
          maxLength={2000}
          defaultValue={entry?.data.notes}
        />
      </label>
      <button disabled={busy}>Сохранить запись</button>
    </form>
  )
}
export function PatientJournal({
  profile,
  ...action
}: ProfileAction & { profile: Profile }) {
  const { session, busy, save } = action
  const { timezone, enabled, channels } = profile.reminders
  const [day, setDay] = useState('')
  const loadDoses = useCallback(
    (session: string, offset: number, signal: AbortSignal) =>
      bff.doses(session, offset, signal, day),
    [day],
  )
  const date = (instant: string) =>
    new Date(instant).toLocaleString('ru', { timeZone: timezone })
  return (
    <>
      <section className="cabinet-section">
        <h2>Журнал приёмов</h2>
        <label className="cabinet-field">
          День журнала (по умолчанию сегодня)
          <input
            type="date"
            value={day}
            onChange={(e) => setDay(e.target.value)}
          />
        </label>
        <JournalList
          key={day}
          live={!day}
          session={session}
          load={loadDoses}
          render={(d) => (
            <li key={d.dose_id}>
              <strong>
                {
                  profile.medications.find(
                    (m) => m.medication_id === d.medication_id,
                  )?.regimen.name
                }
              </strong>
              {date(d.scheduled_at)} ·{' '}
              {
                {
                  scheduled: 'По расписанию',
                  taken: 'Принят',
                  missed: 'Пропущен',
                }[d.status]
              }{' '}
              <button
                disabled={busy}
                onClick={() => save(bff.markDose(session, d.dose_id, 'taken'))}
              >
                Принят
              </button>
              <button
                disabled={busy}
                onClick={() => save(bff.markDose(session, d.dose_id, 'missed'))}
              >
                Пропущен
              </button>
            </li>
          )}
        />
      </section>
      <section className="cabinet-section">
        <h2>Дневник</h2>
        <details>
          <summary>Новая запись</summary>
          <DiaryForm {...action} />
        </details>
        <JournalList
          session={session}
          load={bff.diary}
          render={(e) => (
            <li key={e.entry_id}>
              <details>
                <summary>{e.data.entry_date}</summary>
                <DiaryForm {...action} entry={e} />
                <button
                  disabled={busy}
                  onClick={() => {
                    if (window.confirm('Удалить эту запись дневника?'))
                      save(bff.deleteDiary(session, e.entry_id))
                  }}
                >
                  Удалить запись
                </button>
              </details>
            </li>
          )}
        />
      </section>
      <section className="cabinet-section">
        <h2>Напоминания</h2>
        <form
          className="cabinet-form"
          onSubmit={(e) => {
            e.preventDefault()
            const f = new FormData(e.currentTarget)
            save(
              bff.saveSettings(
                session,
                f.has('enabled'),
                String(f.get('timezone')),
              ),
            )
          }}
        >
          <label>
            Часовой пояс IANA
            <input name="timezone" defaultValue={timezone} required />
          </label>
          <label>
            <input
              type="checkbox"
              name="enabled"
              defaultChecked={enabled && channels.includes('in_app')}
            />
            Уведомления в кабинете
          </label>
          <p>Письма и push-уведомления не отправляются.</p>
          <button disabled={busy}>Сохранить настройки</button>
        </form>
      </section>
      <section className="cabinet-section">
        <h2>Уведомления</h2>
        <JournalList
          session={session}
          live
          load={bff.notices}
          render={(n) => (
            <li key={n.notification_id}>
              {date(n.created_at)} · {n.text}{' '}
              {n.read ? (
                'Прочитано'
              ) : (
                <button
                  disabled={busy}
                  onClick={() =>
                    save(bff.readNotice(session, n.notification_id))
                  }
                >
                  Отметить прочитанным
                </button>
              )}
            </li>
          )}
        />
      </section>
    </>
  )
}
