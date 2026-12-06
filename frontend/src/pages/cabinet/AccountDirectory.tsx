import { useCallback, useRef, useState } from 'react'
import { Link } from 'react-router'
import { adminPath } from '@shared/adminRoute'
import { bff } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { Dialog } from '@shared/ui/Dialog'
import {
  EmptyState,
  Field,
  LoadingState,
  StatusBadge,
} from '@shared/ui/Workspace'
import { DeleteMessage } from '../../features/community/MessageActions'
import { PublicationRestrictionForm } from '../../features/community/PublicationRestriction'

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
const pageSize = 20

function Pages({
  offset,
  total,
  set,
  label = 'Страницы реестра',
  busy = false,
}: {
  offset: number
  total?: number
  set: (n: number) => void
  label?: string
  busy?: boolean
}) {
  const end = Math.min(offset + pageSize, total ?? 0)
  const start = Math.min(offset + 1, end)
  return (
    <nav className="work-actions" aria-label={label}>
      <button
        type="button"
        className="work-quiet-button"
        disabled={busy || offset === 0}
        onClick={() => set(Math.max(0, offset - pageSize))}
      >
        Назад
      </button>
      <span className="account-page-count" aria-live="polite">
        {total !== undefined &&
          `${start === end ? end : `${start}–${end}`} из ${total}`}
      </span>
      <button
        type="button"
        className="work-quiet-button"
        disabled={busy || offset + pageSize >= (total ?? 0)}
        onClick={() => set(offset + pageSize)}
      >
        Далее
      </button>
    </nav>
  )
}

type Account = Awaited<ReturnType<typeof bff.accounts>>['items'][number]
type AuthorItem = Awaited<ReturnType<typeof bff.authorContent>>['items'][number]

function AuthorItemRow({
  item,
  session,
  reload,
}: {
  item: AuthorItem
  session: string
  reload: () => void
}) {
  const { id, kind, status, title, body, topic_id: parent } = item
  const topic = kind === 'topic' ? id : kind === 'comment' ? parent : undefined
  const discussion = topic && (kind === 'comment' || status === 'published')
  const editorial = kind === 'article' || kind === 'doctor_route'
  return (
    <li
      className={`work-list__row work-list__row--content${discussion ? ' author-topic-row' : ''}`}
    >
      <div className="work-panel__head">
        {editorial ? (
          <Link to={adminPath() + '?material=' + encodeURIComponent(id)}>
            {title}
          </Link>
        ) : discussion ? (
          <Link
            className="author-topic-row__link"
            to={'/community/' + encodeURIComponent(topic)}
          >
            {title}
          </Link>
        ) : (
          <strong>{title}</strong>
        )}
        <StatusBadge>{statuses[status] ?? status}</StatusBadge>
      </div>
      <small className="work-muted">{kinds[kind]}</small>
      <p>{body}</p>
      {topic && status !== 'hidden' && status !== 'rejected' && (
        <DeleteMessage
          topic={topic}
          postId={kind === 'comment' ? id : undefined}
          session={session}
          done={reload}
        />
      )}
    </li>
  )
}

function AccountProfile({
  account,
  email,
  session,
  onDismiss,
  onRestrictionSaved,
}: {
  account: Account
  email: string
  session: string
  onDismiss: () => void
  onRestrictionSaved: () => void
}) {
  const { id } = account
  const [page, setPage] = useState<{ offset: number; total?: number }>({
    offset: 0,
  })
  const scrollBody = useRef<HTMLDivElement>(null)
  const { state, previousData, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.authorContent(session, id, page.offset, s),
      [id, session, page.offset],
    ),
  )
  const data = state.status === 'success' ? state.data : undefined
  const total = data?.total ?? previousData?.total ?? page.total
  return (
    <Dialog
      title="Карточка пользователя"
      wide
      fixedHeight
      onDismiss={onDismiss}
      bodyRef={scrollBody}
      footer={
        <Pages
          label="Страницы материалов"
          offset={page.offset}
          total={total}
          busy={state.status === 'loading'}
          set={(offset) => {
            if (scrollBody.current) scrollBody.current.scrollTop = 0
            setPage({ offset, total })
          }}
        />
      }
    >
      <div className="work-panel__head">
        <div>
          {email && <strong>{email}</strong>}
          <p className="work-muted">
            ID <code>{id}</code>
          </p>
        </div>
        <StatusBadge>{roles[account.role] ?? 'Без роли'}</StatusBadge>
      </div>
      {account.role !== 'admin' && (
        <PublicationRestrictionForm
          session={session}
          author={id}
          current={account.publication_restriction}
          onSaved={onRestrictionSaved}
        />
      )}
      <section className="work-stack">
        <h3>Материалы пользователя</h3>
        {data && (
          <div className="work-stack" data-reveal>
            {!data.items.length ? (
              <EmptyState>Статей, тем и комментариев пока нет.</EmptyState>
            ) : (
              <ul className="work-list">
                {data.items.map((item) => (
                  <AuthorItemRow
                    key={item.id}
                    item={item}
                    session={session}
                    reload={reload}
                  />
                ))}
              </ul>
            )}
          </div>
        )}
        {state.status === 'loading' && (
          <LoadingState>Загрузка материалов…</LoadingState>
        )}
        {state.status === 'error' && (
          <RequestStatus {...state} onRetry={reload} />
        )}
      </section>
    </Dialog>
  )
}
export function AccountDirectory({ session }: { session: string }) {
  const [filters, setFilters] = useState({ email: '', role: '' }),
    [offset, setOffset] = useState(0),
    [selected, select] = useState('')
  const { state, previousData, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) =>
        bff.accounts(session, filters.email, filters.role, offset, s),
      [session, filters, offset],
    ),
  )
  const data = state.status === 'success' ? state.data : previousData
  const account = data?.items.find((item) => item.id === selected)
  return (
    <section className="work-panel" aria-label="Реестр пользователей">
      <h2>Пользователи</h2>
      <p>Для поиска по адресу введите email полностью.</p>
      <form
        className="work-form-grid"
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
        <Field label="Поиск по точному email">
          <input type="email" name="email" maxLength={254} />
        </Field>
        <Field label="Фильтр по роли">
          <select name="role">
            <option value="">Все роли</option>
            {Object.entries(roles).map(([v, n]) => (
              <option key={v} value={v}>
                {n}
              </option>
            ))}
          </select>
        </Field>
        <footer className="work-actions">
          <button>Найти пользователей</button>
        </footer>
      </form>
      <div className="work-stack">
        {data &&
          (data.items.length ? (
            <div
              className="work-stack"
              data-reveal={state.status === 'success' || undefined}
            >
              <ul className="work-list account-list">
                {data.items.map((u) => (
                  <li
                    className="work-list__row work-panel__head"
                    key={u.id}
                    data-role={u.role}
                  >
                    <div className="work-stack">
                      <button
                        className="work-quiet-button"
                        type="button"
                        data-account-id={u.id}
                        title={filters.email || u.id}
                        aria-haspopup="dialog"
                        onClick={() => select(u.id)}
                      >
                        {filters.email || u.id}
                      </button>
                      {filters.email && (
                        <small className="work-muted">{u.id}</small>
                      )}
                    </div>
                    <StatusBadge>{roles[u.role] ?? 'Без роли'}</StatusBadge>
                  </li>
                ))}
              </ul>
              <Pages
                offset={offset}
                total={data.total}
                set={(n) => {
                  select('')
                  setOffset(n)
                }}
              />
            </div>
          ) : (
            <EmptyState>Пользователи не найдены.</EmptyState>
          ))}
        {!data && state.status === 'loading' && <LoadingState />}
        {state.status === 'error' && (
          <RequestStatus {...state} onRetry={reload} />
        )}
      </div>
      {account && (
        <AccountProfile
          key={account.id}
          account={account}
          email={filters.email}
          session={session}
          onDismiss={() => select('')}
          onRestrictionSaved={reload}
        />
      )}
    </section>
  )
}
