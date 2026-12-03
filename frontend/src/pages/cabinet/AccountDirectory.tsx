import { useCallback, useState } from 'react'
import { bff } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'

const roles: Record<string, string> = {
  admin: 'Администратор',
  patient: 'Пациент',
  editor: 'Редактор',
}
const kinds: Record<string, string> = {
  article: 'Статья',
  doctor_route: 'Маршрут',
  topic: 'Тема',
  comment: 'Комментарий',
}
const statuses: Record<string, string> = {
  draft: 'Черновик',
  under_review: 'На проверке',
  approved: 'Одобрено',
  published: 'Опубликовано',
  pending: 'Ожидает модерации',
  hidden: 'Скрыто',
  rejected: 'Отклонено',
}
function Pages({
  offset,
  total,
  set,
}: {
  offset: number
  total: number
  set: (n: number) => void
}) {
  return (
    <div>
      <button disabled={offset === 0} onClick={() => set(offset - 20)}>
        Назад
      </button>{' '}
      <span>
        {offset + 1}–{Math.min(offset + 20, total)} из {total}
      </span>{' '}
      <button disabled={offset + 20 >= total} onClick={() => set(offset + 20)}>
        Далее
      </button>
    </div>
  )
}
function AuthorContent({ session, id }: { session: string; id: string }) {
  const [offset, set] = useState(0)
  const { state, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.authorContent(session, id, offset, s),
      [id, session, offset],
    ),
  )
  return (
    <section>
      <h3>Материалы пользователя</h3>
      <code>{id}</code>
      {state.status === 'success' ? (
        <>
          {!state.data.total ? (
            <p>Статей, тем и комментариев пока нет.</p>
          ) : (
            <>
              <ul>
                {state.data.items.map((i) => (
                  <li key={i.id}>
                    <strong>{i.title}</strong> · {kinds[i.kind]} ·{' '}
                    {statuses[i.status] ?? i.status}
                    <p>{i.body}</p>
                  </li>
                ))}
              </ul>
              <Pages offset={offset} total={state.data.total} set={set} />
            </>
          )}
        </>
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
    </section>
  )
}
export function AccountDirectory({ session }: { session: string }) {
  const [filters, setFilters] = useState({ email: '', role: '' }),
    [offset, setOffset] = useState(0),
    [selected, select] = useState('')
  const { state, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) =>
        bff.accounts(session, filters.email, filters.role, offset, s),
      [session, filters, offset],
    ),
  )
  return (
    <section aria-label="Реестр пользователей">
      <h2>Пользователи</h2>
      <p>
        Все зарегистрированные аккаунты. Для поиска по адресу введите email
        полностью. В карточке доступны только материалы библиотеки и сообщества.
      </p>
      <form
        className="cabinet-form"
        onSubmit={(e) => {
          e.preventDefault()
          const d = new FormData(e.currentTarget)
          setOffset(0)
          select('')
          setFilters({
            email: String(d.get('email')).trim(),
            role: String(d.get('role')),
          })
        }}
      >
        <label>
          Поиск по точному email
          <input type="email" name="email" maxLength={254} />
        </label>
        <label>
          Фильтр по роли
          <select name="role">
            <option value="">Все роли</option>
            {Object.entries(roles).map(([v, n]) => (
              <option key={v} value={v}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <button>Найти пользователей</button>
      </form>
      {state.status === 'success' ? (
        state.data.items.length ? (
          <>
            <ul>
              {state.data.items.map((u) => (
                <li key={u.id}>
                  <button type="button" onClick={() => select(u.id)}>
                    {u.id}
                  </button>{' '}
                  — {roles[u.role] ?? 'Без роли'}
                </li>
              ))}
            </ul>
            <Pages
              offset={offset}
              total={state.data.total}
              set={(n) => {
                select('')
                setOffset(n)
              }}
            />
          </>
        ) : (
          <p>Пользователи не найдены.</p>
        )
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
      {selected && (
        <AuthorContent key={selected} id={selected} session={session} />
      )}
    </section>
  )
}
