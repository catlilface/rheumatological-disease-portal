import { useCallback, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { bff, BffError } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { usePortalPrincipal } from '@shared/api/usePortalPrincipal'
import type {
  CommunityMessage,
  PublicationRestriction,
} from '@shared/api/contracts'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { ActionMenu } from '@shared/ui/ActionMenu'
import { FeedItem, FeedItems } from '@shared/ui/Feed'
import {
  ContextLink,
  EmptyState,
  Field,
  LoadingState,
  PageHeading,
  StatusBadge,
} from '@shared/ui/Workspace'
import { t } from '@shared/i18n'
import './community.css'
import {
  ActionForm,
  DeleteMessageDialog,
  MessageActionDialog,
  ModerationReason,
} from '../../features/community/MessageActions'
import {
  PublicationRestrictionForm,
  PublicationRestrictionNotice,
} from '../../features/community/PublicationRestriction'

function Message({
  msg,
  session,
  onDelete,
  lead = false,
}: {
  msg: CommunityMessage
  session?: string
  onDelete?: () => void
  lead?: boolean
}) {
  const [action, setAction] = useState<'flag' | 'delete' | null>(null)
  // Your own messages can't be reported; admins can still delete them.
  const actions = [
    ...(msg.is_own
      ? []
      : [{ label: t('community.flag'), select: () => setAction('flag') }]),
    ...(onDelete
      ? [
          {
            label: t(
              msg.post_id ? 'community.deletePost' : 'community.deleteTopic',
            ),
            select: () => setAction('delete'),
            danger: true,
          },
        ]
      : []),
  ]
  const author = msg.author_alias.replace(
    /^(Участник [0-9a-f]{8})-[0-9a-f-]{27}$/i,
    '$1',
  )
  return (
    <article className={lead ? 'work-panel thread-lead' : 'thread-message'}>
      <header className="thread-message__byline">
        <span className="thread-message__avatar" aria-hidden="true">
          У
        </span>
        <span title={msg.author_alias}>{author}</span>
        {session && msg.is_own === true && (
          <StatusBadge tone="positive">Вы</StatusBadge>
        )}
        <time dateTime={msg.created_at}>
          {new Date(msg.created_at).toLocaleDateString('ru-RU')}
        </time>
        {session && actions.length > 0 && (
          <ActionMenu
            label={msg.post_id ? 'Действия с ответом' : 'Действия с темой'}
            items={actions}
          />
        )}
      </header>
      {msg.title &&
        (lead ? (
          <h1>{msg.title}</h1>
        ) : (
          <h3>
            <Link to={'/community/' + encodeURIComponent(msg.topic_id)}>
              {msg.title}
            </Link>
          </h3>
        ))}
      <p className="thread-message__body">{msg.body}</p>
      {session && action === 'flag' && (
        <MessageActionDialog
          label={t('community.flag')}
          onDismiss={() => setAction(null)}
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
        />
      )}
      {session && onDelete && action === 'delete' && (
        <DeleteMessageDialog
          topic={msg.topic_id}
          postId={msg.post_id}
          session={session}
          done={onDelete}
          onDismiss={() => setAction(null)}
        />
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
  const [params] = useSearchParams()
  function page(value: number) {
    const next = new URLSearchParams(params)
    if (value) next.set('offset', String(value))
    else next.delete('offset')
    return '?' + next.toString()
  }
  if (!offset && offset + limit >= total) return null
  return (
    <nav className="portal-actions" aria-label={t('community.pages')}>
      {offset > 0 && (
        <Link to={page(Math.max(0, offset - limit))}>
          {t('library.previous')}
        </Link>
      )}
      {offset + limit < total && (
        <Link to={page(offset + limit)}>{t('library.next')}</Link>
      )}
    </nav>
  )
}
function Topic({
  id,
  session,
  onDelete,
}: {
  id: string
  session?: string
  onDelete?: () => void
}) {
  const query = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.communityTopic(id, s, session),
      [id, session],
    ),
  )
  return query.state.status === 'success' ? (
    <div data-reveal>
      <Message
        msg={query.state.data}
        session={session}
        onDelete={onDelete}
        lead
      />
    </div>
  ) : query.state.status === 'loading' ? (
    <LoadingState />
  ) : (
    <RequestStatus {...query.state} onRetry={query.reload} />
  )
}
function Discussion({
  topic,
  session,
  offset,
  admin,
  restriction,
  revalidate,
}: {
  topic?: string
  session?: string
  offset: number
  admin?: boolean
  restriction?: PublicationRestriction
  revalidate: ReturnType<typeof usePortalPrincipal>['revalidate']
}) {
  const navigate = useNavigate()
  const [, setParams] = useSearchParams()
  const [replyPublished, setReplyPublished] = useState(false)
  const { state, previousData, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.messages(topic, offset, s, session),
      [topic, offset, session],
    ),
  )
  const data =
    state.status === 'success'
      ? state.data
      : state.status === 'loading'
        ? previousData
        : undefined
  function showPage(total: number, limit: number) {
    const last = Math.floor(Math.max(0, total - 1) / limit) * limit
    if (offset === last) reload()
    else setParams(last ? { offset: String(last) } : {})
  }
  function deleted(total: number, limit: number) {
    if (offset > 0 && offset >= total) showPage(total, limit)
    else reload()
  }
  return (
    <>
      {restriction?.active && (
        <PublicationRestrictionNotice restriction={restriction} />
      )}
      {topic && (
        <Topic
          id={topic}
          session={session}
          onDelete={
            admin ? () => navigate('/community', { replace: true }) : undefined
          }
        />
      )}
      <div className={topic ? 'work-stack' : 'community-columns'}>
        <section className="work-panel community-feed">
          <header className="work-panel__head">
            <h2>{topic ? t('community.replies') : t('community.topics')}</h2>
            {data && <StatusBadge>{data.total}</StatusBadge>}
          </header>
          {data && (
            <div className="work-stack" data-reveal>
              {data.items.length === 0 && (
                <EmptyState>{t('community.empty')}</EmptyState>
              )}
              <ul className="work-list thread-list">
                <FeedItems>
                  {data.items.map((msg) => (
                    <FeedItem key={msg.post_id ?? msg.topic_id}>
                      <Message
                        msg={msg}
                        session={session}
                        onDelete={
                          admin
                            ? () => deleted(data.total - 1, data.limit)
                            : undefined
                        }
                      />
                    </FeedItem>
                  ))}
                </FeedItems>
              </ul>
              <Pagination {...data} />
            </div>
          )}
          {!data &&
            (state.status === 'loading' ? (
              <LoadingState />
            ) : (
              <RequestStatus {...state} onRetry={reload} />
            ))}
        </section>
        {session && data && !restriction?.active && (
          <section className="work-panel thread-composer">
            <h2>{topic ? t('community.reply') : t('community.newTopic')}</h2>
            <p className="work-muted">
              {t(topic ? 'community.replyNotice' : 'community.reviewNotice')}
            </p>
            <ActionForm
              label={topic ? t('community.reply') : t('community.newTopic')}
              buttonLabel={topic ? t('community.publishReply') : undefined}
              successMessage={topic ? '' : t('community.topicSubmitted')}
              done={
                topic
                  ? () => {
                      setReplyPublished(true)
                      showPage(data.total + 1, data.limit)
                    }
                  : undefined
              }
              onError={async (error, signal) => {
                if (
                  error instanceof BffError &&
                  error.code === 'PUBLICATION_BANNED'
                )
                  await revalidate(signal)
              }}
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
                <Field label={t('community.title')}>
                  <input name="title" maxLength={160} required />
                </Field>
              )}
              <Field label={t('community.body')}>
                <textarea
                  name="body"
                  rows={topic ? 4 : 5}
                  maxLength={4000}
                  required
                />
              </Field>
            </ActionForm>
            {replyPublished && (
              <p role="status">{t('community.replyPublished')}</p>
            )}
          </section>
        )}
        {!session && (
          <aside className="work-panel">
            <Link to="/cabinet">{t('community.signIn')}</Link>
          </aside>
        )}
      </div>
    </>
  )
}
export function Moderation({
  session,
  offset,
}: {
  session: string
  offset: number
}) {
  const { state, reload } = useBffQuery(
    useCallback(
      (s: AbortSignal) => bff.moderationCases(offset, session, s),
      [offset, session],
    ),
  )
  // Admin accounts are protected from bans, so their cards offer no ban form.
  const admins = useBffQuery(
    useCallback(
      async (s: AbortSignal) => {
        const ids = new Set<string>()
        for (let page = 0; ; page += 20) {
          const { items, total } = await bff.accounts(
            session,
            '',
            'admin',
            page,
            s,
          )
          items.forEach((item) => ids.add(item.id))
          if (page + 20 >= total || !items.length) return ids
        }
      },
      [session],
    ),
  )
  const adminIds =
    admins.state.status === 'success' ? admins.state.data : undefined
  // Ban changes apply to every card by the same author.
  const [restrictions, setRestrictions] = useState<
    Record<string, PublicationRestriction>
  >({})
  if (state.status === 'loading') return <LoadingState />
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  return (
    <div className="work-stack" data-reveal>
      {!state.data.items.length && (
        <EmptyState>{t('community.empty')}</EmptyState>
      )}
      <ul className="work-list">
        {state.data.items.map((item) => (
          <li className="work-panel moderation-case" key={item.case_id}>
            <header className="moderation-case__head">
              <h2>
                <StatusBadge
                  tone={item.kind === 'submission' ? 'positive' : 'attention'}
                >
                  {item.kind === 'submission'
                    ? t('community.submission')
                    : t('community.complaint')}
                </StatusBadge>
              </h2>
              {item.target && (
                <span className="moderation-case__id" title={item.target.id}>
                  {item.target.kind === 'topic' ? 'Тема' : 'Ответ'}{' '}
                  <code>{item.target.id}</code>
                </span>
              )}
            </header>
            <div className="moderation-case__quote">
              {item.title && (
                <p className="moderation-case__title">{item.title}</p>
              )}
              <p className="thread-message__body">{item.body}</p>
              {item.reason && (
                <p className="moderation-case__meta">
                  {t('community.reason')}: {item.reason}
                </p>
              )}
            </div>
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
              <ModerationReason required={false} />
            </ActionForm>
            {item.author_id && (
              <footer className="moderation-case__footer">
                <span className="moderation-case__id" title={item.author_id}>
                  Автор <code>{item.author_id}</code>
                </span>
                {adminIds?.has(item.author_id) ? (
                  <StatusBadge>Администратор</StatusBadge>
                ) : (
                  <PublicationRestrictionForm
                    key={item.author_id}
                    session={session}
                    author={item.author_id}
                    current={restrictions[item.author_id]}
                    onSaved={(saved) =>
                      setRestrictions((all) => ({
                        ...all,
                        [item.author_id]: saved,
                      }))
                    }
                  />
                )}
              </footer>
            )}
          </li>
        ))}
      </ul>
      <Pagination {...state.data} />
    </div>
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
  const { state, revalidate } = usePortalPrincipal()
  const user =
    state.status === 'success' && state.data.kind !== 'guest'
      ? state.data
      : undefined
  const admin = user?.roles.includes('admin')
  const session = user?.session_id
  return (
    <section
      className={
        topic
          ? 'work-page portal-flow community-workspace community-workspace--thread'
          : 'work-page portal-flow community-workspace'
      }
    >
      {topic ? (
        <nav className="work-actions" aria-label="Обсуждение">
          <ContextLink to="/community">{t('community.topics')}</ContextLink>
          {admin && (
            <ContextLink to="/moderation" direction="forward">
              {t('community.queue')}
            </ContextLink>
          )}
        </nav>
      ) : (
        <PageHeading
          title={moderation ? t('community.queue') : t('nav.community')}
          navigation={
            moderation && (
              <ContextLink to="/community">{t('community.topics')}</ContextLink>
            )
          }
          actions={
            admin &&
            !moderation && (
              <ContextLink direction="forward" to="/moderation">
                {t('community.queue')}
              </ContextLink>
            )
          }
        />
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
          <Discussion
            key={JSON.stringify([topic, session])}
            topic={topic}
            offset={offset}
            session={session}
            admin={admin}
            restriction={user?.publication_restriction}
            revalidate={revalidate}
          />
        </>
      )}
    </section>
  )
}
