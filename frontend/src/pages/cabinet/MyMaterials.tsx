import { useCallback, useState } from 'react'
import { bff } from '@shared/api/client'
import type { MaterialRevision } from '@shared/api/contracts'
import { useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { EmptyState, LoadingState, StatusBadge } from '@shared/ui/Workspace'
import { materialStates, materialStatusTone } from './materialStatus'

export function MyMaterials({
  session,
  revision,
  open,
}: {
  session: string
  revision: number
  open: (id: string) => void
}) {
  const [status, setStatus] = useState<MaterialRevision['status'] | ''>('')
  const [offset, setOffset] = useState(0)
  const { state, previousData, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.myMaterials(session, status, offset, signal),
      [session, status, offset],
    ),
    revision,
  )
  const loading = state.status === 'loading'
  const data =
    state.status === 'success' ? state.data : loading ? previousData : undefined
  return (
    <section
      className="work-panel"
      aria-label="Мои материалы"
      aria-busy={loading}
    >
      <header className="work-panel__head">
        <h3>Мои материалы</h3>
        <button
          type="button"
          className="work-quiet-button"
          disabled={loading}
          onClick={reload}
        >
          Обновить мои материалы
        </button>
      </header>
      <label className="work-field">
        Статус материала
        <select
          value={status}
          onChange={(event) => {
            setOffset(0)
            setStatus(event.target.value as typeof status)
          }}
        >
          <option value="">Все статусы</option>
          {Object.entries(materialStates).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {data ? (
        <div className="work-stack">
          {data.items.length ? (
            <ul className="work-list">
              {data.items.map((item) => (
                <li className="work-list__row" key={item.id}>
                  <div className="work-panel__head">
                    <button
                      className="work-quiet-button"
                      type="button"
                      onClick={() => open(item.id)}
                    >
                      {item.title}
                    </button>
                    <StatusBadge tone={materialStatusTone(item.status)}>
                      {materialStates[item.status]}
                    </StatusBadge>
                  </div>
                  <p>{item.body}</p>
                  <p className="work-muted">
                    {item.kind === 'doctor_route'
                      ? 'Маршрут к врачу'
                      : 'Статья'}{' '}
                    · Версия {item.version} · Обновлено{' '}
                    <time dateTime={item.updated_at}>
                      {new Date(item.updated_at).toLocaleDateString('ru-RU')}
                    </time>
                  </p>
                  {item.status === 'rejected' && item.rejection_reason && (
                    <p>
                      <strong>Причина отклонения:</strong>{' '}
                      {item.rejection_reason}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState>
              {status
                ? 'Материалов с таким статусом пока нет.'
                : offset
                  ? 'На этой странице материалов нет.'
                  : 'У вас пока нет материалов.'}
            </EmptyState>
          )}
          <nav className="work-actions" aria-label="Страницы моих материалов">
            {offset > 0 && (
              <button
                type="button"
                disabled={loading}
                onClick={() => setOffset(Math.max(0, offset - data.limit))}
              >
                Предыдущие материалы
              </button>
            )}
            <span className="work-muted">Всего: {data.total}</span>
            {offset + data.limit < data.total && (
              <button
                type="button"
                disabled={loading}
                onClick={() => setOffset(offset + data.limit)}
              >
                Следующие материалы
              </button>
            )}
          </nav>
        </div>
      ) : loading ? (
        <LoadingState compact />
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
    </section>
  )
}
