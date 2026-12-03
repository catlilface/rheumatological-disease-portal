import { useCallback, useState } from 'react'
import { bff, BffError, type Command } from '@shared/api/client'
import type { EditorialTransition, Operation } from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { MaterialForm } from './MaterialForm'

const states = {
  draft: 'Черновик',
  under_review: 'На проверке',
  approved: 'Одобрен',
  published: 'Опубликован',
}
type Selection = { id: string; version?: number }
type Role = 'editor' | 'admin'
type Apply = (task: Command<Operation>, deleted?: boolean) => void

function ExistingMaterial({
  session,
  role,
  selection,
  apply,
}: {
  session: string
  role: Role
  selection: Selection
  apply: Apply
}) {
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) =>
        bff.material(session, selection.id, selection.version, signal),
      [session, selection],
    ),
  )
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const r = state.data
  const content = r.content
  const transition = (name: EditorialTransition) =>
    apply(bff.transitionMaterial(session, r, name), name === 'delete')
  return (
    <section>
      <h3>{content.title}</h3>
      <p>
        ID: <code>{r.material_id}</code> · Версия {r.version} ·{' '}
        {states[r.status]}
      </p>
      {selection.version !== undefined || role === 'admin' ? (
        <>
          <p>{content.summary}</p>
          <p className="material-text">{content.body_markdown}</p>
          <p>Версия исходника: {content.source_version ?? 'неизвестна'}</p>
          <ul>
            {content.sources.map((s, i) => (
              <li key={i}>
                {s.title} — {s.url}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <MaterialForm
          key={r.version}
          initial={content}
          save={(b) => apply(bff.updateMaterial(session, r, b))}
          submitForReview={
            r.status === 'draft' ? () => transition('submissions') : undefined
          }
        />
      )}
      {selection.version !== undefined ? (
        <p>Историческая версия доступна только для чтения.</p>
      ) : (
        role === 'admin' && (
          <>
            {r.status === 'under_review' && (
              <button type="button" onClick={() => transition('approvals')}>
                Одобрить
              </button>
            )}
            {r.status === 'approved' && (
              <button type="button" onClick={() => transition('publications')}>
                Опубликовать
              </button>
            )}
            {r.status === 'published' && (
              <button
                type="button"
                onClick={() => transition('unpublications')}
              >
                Снять с публикации
              </button>
            )}
            <details>
              <summary>Удаление материала</summary>
              <p>Материал исчезнет из выдачи. История сохранится.</p>
              <button type="button" onClick={() => transition('delete')}>
                Подтвердить удаление
              </button>
            </details>
          </>
        )
      )}
    </section>
  )
}

function ReviewQueue({
  session,
  open,
}: {
  session: string
  open: (id: string) => void
}) {
  const [offset, setOffset] = useState(0)
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.reviewQueue(session, offset, signal),
      [session, offset],
    ),
  )
  return (
    <section aria-label="К публикации в библиотеке">
      <h3>К публикации в библиотеке</h3>
      <button type="button" onClick={reload}>
        Обновить список
      </button>
      {state.status === 'success' ? (
        <>
          {state.data.items.length ? (
            <ul>
              {state.data.items.map((row) => (
                <li key={row.material_id}>
                  <button type="button" onClick={() => open(row.material_id)}>
                    {row.title}
                  </button>{' '}
                  — {states[row.status]}
                </li>
              ))}
            </ul>
          ) : (
            <p>
              {offset
                ? 'На этой странице материалов нет.'
                : 'Материалов на проверке или к публикации пока нет.'}
            </p>
          )}
          {offset > 0 && (
            <button type="button" onClick={() => setOffset(offset - 20)}>
              Предыдущие материалы
            </button>
          )}
          {offset + 20 < state.data.total && (
            <button type="button" onClick={() => setOffset(offset + 20)}>
              Следующие материалы
            </button>
          )}
        </>
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
    </section>
  )
}

export function EditorialDesk({
  session,
  role,
}: {
  session: string
  role: Role
}) {
  const [selection, select] = useState<Selection | null>(null)
  const [deleted, setDeleted] = useState(false)
  const [queueVersion, refreshQueue] = useState(0)
  const action = useBffCommand<void>()
  function apply(task: Command<Operation>, removing = false) {
    void action.run(async (signal, pending) => {
      const op = await task(signal, pending)
      const ref = op.resources.find(
        (r) =>
          r.resource_type === 'knowledge_article' ||
          r.resource_type === 'doctor_route',
      )
      if (!ref) throw new BffError('INVALID_RESPONSE', 0, false)
      refreshQueue((version) => version + 1)
      setDeleted(removing)
      select(removing ? null : { id: ref.resource_id })
    })
  }
  return (
    <section aria-label="Редакция библиотеки">
      <h2>Редакция библиотеки</h2>
      <p>
        {role === 'admin'
          ? 'Выберите материал из списка. Проверьте текст и источники, нажмите «Одобрить», а затем «Опубликовать». Уже опубликованный материал или прежнюю редакцию можно открыть по ID.'
          : 'Сохраните черновик с источниками и отправьте на рецензирование. Материал появится в списке администратора.'}
      </p>
      <fieldset disabled={action.busy || action.retryable}>
        <legend>Материал</legend>
        {role === 'admin' && (
          <ReviewQueue
            key={queueVersion}
            session={session}
            open={(id) => {
              action.reset()
              setDeleted(false)
              select({ id })
            }}
          />
        )}
        <form
          className="cabinet-form"
          onSubmit={(e) => {
            e.preventDefault()
            const data = new FormData(e.currentTarget)
            const v = data.get('version')
            action.reset()
            setDeleted(false)
            select({
              id: String(data.get('id')).trim(),
              version: v ? Number(v) : undefined,
            })
          }}
        >
          <label>
            ID материала
            <input name="id" required />
          </label>
          <label>
            Номер версии (пусто — текущая)
            <input
              type="number"
              min="1"
              max={Number.MAX_SAFE_INTEGER}
              name="version"
            />
          </label>
          <button>Открыть материал</button>
        </form>
        {selection && role === 'editor' && (
          <button
            type="button"
            onClick={() => {
              action.reset()
              select(null)
            }}
          >
            Новый материал
          </button>
        )}
        {selection ? (
          <ExistingMaterial
            role={role}
            session={session}
            selection={selection}
            apply={apply}
          />
        ) : (
          role === 'editor' && (
            <MaterialForm save={(b) => apply(bff.createMaterial(session, b))} />
          )
        )}
      </fieldset>
      {deleted && <p role="status">Материал удалён.</p>}
      {action.state.status === 'error' &&
      action.state.error instanceof BffError &&
      action.state.error.code === 'MATERIAL_VERSION_CONFLICT' &&
      selection ? (
        <p role="alert">
          Материал изменился.{' '}
          <button
            onClick={() => {
              action.reset()
              select({ id: selection.id })
            }}
          >
            Загрузить текущую версию
          </button>
        </p>
      ) : (
        <RequestStatus
          {...action.state}
          onRetry={action.retryable ? action.retry : undefined}
        />
      )}
    </section>
  )
}
