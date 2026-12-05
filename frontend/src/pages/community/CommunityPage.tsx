import { useCallback, useEffect, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { bff, type Command } from '@shared/api/client'
import { onSessionChange } from '@shared/api/sessionChange'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import type { CommunityMessage, Operation } from '@shared/api/contracts'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { t } from '@shared/i18n'

function ActionForm({
  children,
  label,
  submit,
  done,
}: {
  children: ReactNode
  label: string
  submit: (data: FormData) => Command<Operation>
  done?: () => void
}) {
  const action = useBffCommand<Operation>()
  return (
    <form
      className="portal-flow"
      onSubmit={(event) => {
        event.preventDefault()
        const form = event.currentTarget
        const task = submit(new FormData(form))
        void action.run(async (signal, pending) => {
          const op = await task(signal, pending)
          if (!signal.aborted) {
            form.reset()
            done?.()
          }
          return op
        })
      }}
    >
      <fieldset disabled={action.busy}>
        <legend>{label}</legend>
        {children}
        <button type="submit">{t('community.send')}</button>
      </fieldset>
      <RequestStatus
        {...action.state}
        onRetry={action.retryable ? action.retry : undefined}
      />
      {action.state.status === 'success' && (
        <p role="status">{t('community.received')}</p>
      )}
    </form>
  )
}
const reasonField = (required: boolean) => (
  <label>
    {t(required ? 'community.reason' : 'community.optionalReason')}
    <textarea name="reason" maxLength={500} required={required} />
  </label>
)
function Message({
  msg,
  session,
}: {
  msg: CommunityMessage
  session?: string
}) {
  return (
    <article>
      {msg.title && (
        <h2>
          <Link to={'/community/' + encodeURIComponent(msg.topic_id)}>
            {msg.title}
          </Link>
        </h2>
      )}
      <p>{msg.body}</p>
      <small>
        {msg.author_alias} ·{' '}
        <time dateTime={msg.created_at}>
          {new Date(msg.created_at).toLocaleDateString('ru-RU')}
        </time>
      </small>
      {session && (
        <details>
          <summary>{t('community.flag')}</summary>
          <ActionForm
            label={t('community.flag')}
            submit={(data) =>
              bff.flagMessage(
                {
                  kind: msg.post_id ? 'post' : 'topic',
                  id: msg.post_id ?? msg.topic_id,
                },
                String(data.get('reason')),
                session,
              )
            }
          >
            {reasonField(true)}
          </ActionForm>
        </details>
      )}
    </article>
  )
}
function Pagination({
  limit,
  offset,
  total,
}: {
  limit: number
  offset: number
  total: number
}) {
  return (
    <nav className="portal-actions" aria-label={t('community.pages')}>
      {offset > 0 && (
        <Link to={'?offset=' + Math.max(0, offset - limit)}>
          {t('library.previous')}
        </Link>
      )}
      {offset + limit < total && (
        <Link to={'?offset=' + (offset + limit)}>{t('library.next')}</Link>
      )}
    </nav>
  )
}
function Topic({ id, session }: { id: string; session?: string }) {
  const query = useBffQuery(
    useCallback((s: AbortSignal) => bff.communityTopic(id, s), [id]),
  )
  return query.state.status === 'success' ? (
    <Message msg={query.state.data} session={session} />
  ) : (
    <RequestStatus {...query.state} onRetry={query.reload} />
  )
}
function Discussion({
  topic,
  session,
  offset,
}: {
  topic?: string
  session?: string
  offset: number
}) {
  const { state, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.messages(topic, offset, s),
      [topic, offset],
    ),
  )
  return (
    <>
      {topic && <Topic id={topic} session={session} />}
      <h2>{topic ? t('community.replies') : t('community.topics')}</h2>
      {state.status === 'success' ? (
        <>
          {state.data.items.length === 0 && <p>{t('community.empty')}</p>}
          <ul className="material-list">
            {state.data.items.map((msg) => (
              <li key={msg.post_id ?? msg.topic_id}>
                <Message msg={msg} session={session} />
              </li>
            ))}
          </ul>
          <Pagination {...state.data} />
        </>
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
      {session && state.status === 'success' ? (
        <>
          <p>{t('community.reviewNotice')}</p>
          <ActionForm
            label={topic ? t('community.reply') : t('community.newTopic')}
            submit={(data) =>
              bff.submitMessage(
                topic,
                String(data.get('body')),
                String(data.get('title') ?? ''),
                session,
              )
            }
          >
            {!topic && (
              <label>
                {t('community.title')}
                <input name="title" maxLength={160} required />
              </label>
            )}
            <label>
              {t('community.body')}
              <textarea name="body" maxLength={4000} required />
            </label>
          </ActionForm>
        </>
      ) : (
        !session && <Link to="/cabinet">{t('community.signIn')}</Link>
      )}
    </>
  )
}
function Moderation({ session, offset }: { session: string; offset: number }) {
  const { state, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.moderationCases(offset, session, s),
      [offset, session],
    ),
  )
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  return (
    <>
      {!state.data.items.length && <p>{t('community.empty')}</p>}
      <ul className="material-list">
        {state.data.items.map((item) => (
          <li key={item.case_id}>
            <h2>
              {item.kind === 'submission'
                ? t('community.submission')
                : t('community.complaint')}
            </h2>
            {item.title && <p>{item.title}</p>}
            <p>{item.body}</p>
            {item.reason && (
              <p>
                {t('community.reason')}: {item.reason}
              </p>
            )}
            <ActionForm
              label={t('community.decision')}
              done={reload}
              submit={(data) =>
                bff.decideCase(
                  item.case_id,
                  String(data.get('action')),
                  String(data.get('reason')),
                  item.version,
                  session,
                )
              }
            >
              <label>
                {t('community.action')}
                <select name="action" required defaultValue="">
                  <option value="" disabled>
                    {t('community.choose')}
                  </option>
                  {(item.kind === 'submission'
                    ? (['approve', 'reject'] as const)
                    : (['hide', 'dismiss'] as const)
                  ).map((v) => (
                    <option key={v} value={v}>
                      {t(`community.${v}`)}
                    </option>
                  ))}
                </select>
              </label>
              {reasonField(false)}
            </ActionForm>
          </li>
        ))}
      </ul>
      <Pagination {...state.data} />
    </>
  )
}
export function CommunityPage({
  moderation = false,
}: {
  moderation?: boolean
}) {
  const { topic } = useParams()
  const [params] = useSearchParams()
  const raw = Number(params.get('offset'))
  const offset = Number.isSafeInteger(raw) && raw >= 0 ? raw : 0
  const { state, reload } = useBffQuery(bff.principal)
  const user =
    state.status === 'success' && state.data.kind !== 'guest'
      ? state.data
      : undefined
  const admin = user?.roles.includes('admin')
  const session = user?.session_id
  useEffect(() => {
    const controller = new AbortController()
    function revalidate() {
      void bff.principal(controller.signal).then(
        (p) => {
          if (
            !controller.signal.aborted &&
            (p.session_id !== session || p.roles.includes('admin') !== admin)
          )
            reload()
        },
        () => {
          if (!controller.signal.aborted && session) reload()
        },
      )
    }
    window.addEventListener('focus', revalidate, { signal: controller.signal })
    window.addEventListener('pageshow', revalidate, {
      signal: controller.signal,
    })
    const stop = onSessionChange(reload)
    return () => {
      controller.abort()
      stop()
    }
  }, [admin, session, reload])
  return (
    <section className="article portal-flow">
      <h1>{moderation ? t('community.queue') : t('nav.community')}</h1>
      {(topic || moderation) && (
        <Link to="/community">{t('community.topics')}</Link>
      )}
      {moderation ? (
        admin && session ? (
          <Moderation key={session} session={session} offset={offset} />
        ) : state.status === 'loading' ? (
          <RequestStatus status="loading" />
        ) : (
          <p>{t('community.adminOnly')}</p>
        )
      ) : (
        <>
          {admin && <Link to="/moderation">{t('community.queue')}</Link>}
          <Discussion
            key={JSON.stringify([topic, session])}
            topic={topic}
            offset={offset}
            session={session}
          />
        </>
      )}
    </section>
  )
}
