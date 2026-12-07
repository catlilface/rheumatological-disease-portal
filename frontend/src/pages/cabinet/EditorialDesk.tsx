import { useCallback, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { bff, BffError, type Command } from '@shared/api/client'
import type {
  EditorialTransition,
  Operation,
  PublicationRestriction,
} from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import {
  ContextLink,
  EmptyState,
  Field,
  LoadingIndicator,
  LoadingState,
  StatusBadge,
} from '@shared/ui/Workspace'
import { newMaterialRoute } from '@shared/routes'
import { MaterialForm } from './MaterialForm'
import { MyMaterials } from './MyMaterials'
import { RejectMaterial } from './RejectMaterial'
import {
  materialStates as states,
  materialStatusTone as statusTone,
} from './materialStatus'

type Selection = { id: string; version?: number }
type Role = 'editor' | 'admin'
type Apply = (task: Command<Operation>, deleted?: boolean) => void

function materialId(op: Operation) {
  const ref = op.resources.find(
    (r) =>
      r.resource_type === 'knowledge_article' ||
      r.resource_type === 'doctor_route',
  )
  if (!ref) throw new BffError('INVALID_RESPONSE', 0, false)
  return ref.resource_id
}

function ExistingMaterial({
  session,
  role,
  selection,
  apply,
  readOnly,
}: {
  session: string
  role: Role
  selection: Selection
  apply: Apply
  readOnly: boolean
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
  const transition = (name: EditorialTransition, reason?: string) =>
    apply(bff.transitionMaterial(session, r, name, reason), name === 'delete')
  return (
    <section className="work-panel" data-reveal>
      <header className="work-panel__head">
        <div className="editorial-material-title">
          <h3>{content.title}</h3>
          <p className="work-muted">
            ID: <code>{r.material_id}</code> · Версия {r.version} ·{' '}
            {states[r.status]}
          </p>
        </div>
        <StatusBadge tone={statusTone(r.status)}>
          {states[r.status]}
        </StatusBadge>
      </header>
      {r.status === 'rejected' && r.rejection_reason && (
        <p>
          <strong>Причина отклонения:</strong> {r.rejection_reason}
        </p>
      )}
      {selection.version !== undefined || role === 'admin' || readOnly ? (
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
              <>
                <button type="button" onClick={() => transition('approvals')}>
                  Одобрить
                </button>
                <RejectMaterial
                  reject={(reason) => transition('rejections', reason)}
                />
              </>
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
  revision,
}: {
  session: string
  open: (id: string) => void
  revision: number
}) {
  const [offset, setOffset] = useState(0)
  const { state, previousData, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.reviewQueue(session, offset, signal),
      [session, offset],
    ),
    revision,
  )
  const loading = state.status === 'loading'
  const data =
    state.status === 'success' ? state.data : loading ? previousData : undefined
  return (
    <section className="work-panel" aria-label="К публикации в библиотеке">
      <div className="work-panel__head">
        <h3>К публикации в библиотеке</h3>
        <button
          className="work-quiet-button work-refresh"
          type="button"
          aria-busy={loading}
          aria-disabled={loading}
          onClick={() => {
            if (!loading) reload()
          }}
        >
          <span>Обновить список</span>
          {loading && <LoadingIndicator />}
        </button>
      </div>
      <div className="work-stack work-queue" aria-busy={loading}>
        {data ? (
          <div
            className="work-stack"
            data-reveal={state.status === 'success' || undefined}
          >
            {data.items.length ? (
              <ul className="work-list">
                {data.items.map((row) => (
                  <li
                    className="work-list__row work-panel__head"
                    key={row.material_id}
                  >
                    <button
                      className="work-quiet-button"
                      type="button"
                      onClick={() => open(row.material_id)}
                    >
                      {row.title}
                    </button>
                    <StatusBadge tone={statusTone(row.status)}>
                      {states[row.status]}
                    </StatusBadge>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState>
                {offset
                  ? 'На этой странице материалов нет.'
                  : 'Материалов на проверке или к публикации пока нет.'}
              </EmptyState>
            )}
            {offset > 0 && (
              <button type="button" onClick={() => setOffset(offset - 20)}>
                Предыдущие материалы
              </button>
            )}
            {offset + 20 < data.total && (
              <button type="button" onClick={() => setOffset(offset + 20)}>
                Следующие материалы
              </button>
            )}
          </div>
        ) : loading ? (
          <LoadingState compact />
        ) : (
          <RequestStatus {...state} onRetry={reload} />
        )}
      </div>
    </section>
  )
}

export function EditorialDesk({
  session,
  role,
  restricted = false,
  revalidate,
}: {
  session: string
  role: Role
  restricted?: boolean
  revalidate?: (
    signal: AbortSignal,
  ) => Promise<PublicationRestriction | undefined>
}) {
  const [params, setParams] = useSearchParams()
  const selection = useMemo<Selection | null>(() => {
    const id = params.get('material')
    const version = Number(params.get('version'))
    return id
      ? {
          id,
          version:
            Number.isSafeInteger(version) && version > 0 ? version : undefined,
        }
      : null
  }, [params])
  const [deleted, setDeleted] = useState(false)
  const [queueVersion, refreshQueue] = useState(0)
  const action = useBffCommand<void>()
  function select(next: Selection | null) {
    const query = new URLSearchParams(params)
    if (next) query.set('material', next.id)
    else query.delete('material')
    if (next?.version) query.set('version', String(next.version))
    else query.delete('version')
    setParams(query)
  }
  function apply(task: Command<Operation>, removing = false) {
    void action.run(async (signal, pending) => {
      let op: Operation
      try {
        op = await task(signal, pending)
      } catch (error) {
        // Refresh the account so the ban notice appears, and still report
        // the rejected action instead of ending silently.
        if (
          error instanceof BffError &&
          error.code === 'PUBLICATION_BANNED' &&
          !signal.aborted
        )
          await revalidate?.(signal)
        throw error
      }
      signal.throwIfAborted()
      const id = materialId(op)
      refreshQueue((version) => version + 1)
      setDeleted(removing)
      select(removing ? null : { id })
    })
  }
  return (
    <section className="work-stack" aria-label="Редакция библиотеки">
      <div className="work-panel__head">
        <h2>Редакция библиотеки</h2>
        {role === 'editor' && !restricted && (
          <Link className="primary-link" to={newMaterialRoute}>
            Новая статья
          </Link>
        )}
      </div>
      <fieldset
        className="work-form-frame editorial-workflow"
        disabled={action.busy || action.retryable}
      >
        <legend>Материал</legend>
        {role === 'admin' && (
          <ReviewQueue
            revision={queueVersion}
            session={session}
            open={(id) => {
              action.reset()
              setDeleted(false)
              select({ id })
            }}
          />
        )}
        {role === 'editor' && (
          <MyMaterials
            session={session}
            revision={queueVersion}
            open={(id) => {
              action.reset()
              setDeleted(false)
              refreshQueue((value) => value + 1)
              select({ id })
            }}
          />
        )}
        <form
          className="work-panel work-form-grid editorial-lookup"
          onSubmit={(e) => {
            e.preventDefault()
            const data = new FormData(e.currentTarget)
            const v = data.get('version')
            action.reset()
            setDeleted(false)
            const id = String(data.get('id')).trim()
            if (id) {
              refreshQueue((value) => value + 1)
              select({ id, version: v ? Number(v) : undefined })
            }
          }}
        >
          <h3>Открыть по ID</h3>
          <Field label="ID материала">
            <input name="id" required spellCheck={false} />
          </Field>
          <Field label="Номер версии (пусто — текущая)">
            <input
              type="number"
              min="1"
              max={Number.MAX_SAFE_INTEGER}
              name="version"
            />
          </Field>
          <footer className="work-actions">
            <button>Открыть материал</button>
          </footer>
        </form>
        {selection && (
          <div className="editorial-selection">
            <ExistingMaterial
              key={queueVersion}
              role={role}
              session={session}
              selection={selection}
              apply={apply}
              readOnly={restricted}
            />
          </div>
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
              refreshQueue((value) => value + 1)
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

export function NewMaterial({
  session,
  revalidate,
}: {
  session: string
  revalidate: NonNullable<Parameters<typeof EditorialDesk>[0]['revalidate']>
}) {
  const action = useBffCommand<void>()
  const navigate = useNavigate()
  return (
    <div className="work-stack">
      <ContextLink to="/cabinet">К редакции библиотеки</ContextLink>
      <section className="work-panel">
        <fieldset
          className="work-form-frame"
          disabled={action.busy || action.retryable}
        >
          <legend>Новый материал</legend>
          <MaterialForm
            save={(body) => {
              const task = bff.createMaterial(session, body)
              void action.run(async (signal, pending) => {
                try {
                  const op = await task(signal, pending)
                  signal.throwIfAborted()
                  navigate(
                    '/cabinet?material=' + encodeURIComponent(materialId(op)),
                    { replace: true },
                  )
                } catch (error) {
                  if (
                    error instanceof BffError &&
                    error.code === 'PUBLICATION_BANNED'
                  )
                    await revalidate(signal)
                  throw error
                }
              })
            }}
          />
        </fieldset>
        <RequestStatus
          {...action.state}
          onRetry={action.retryable ? action.retry : undefined}
        />
      </section>
    </div>
  )
}
