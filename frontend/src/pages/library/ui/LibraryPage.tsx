import { useCallback } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { adminPath } from '@shared/adminRoute'
import { bff, BffError } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { usePortalPrincipal } from '@shared/api/usePortalPrincipal'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { ReviewedMaterial } from '@shared/ui/ReviewedMaterial'
import { ContextLink, LoadingState } from '@shared/ui/Workspace'
import '@shared/ui/reader.css'

export function LibraryPage() {
  const [params] = useSearchParams()
  const page = Number(params.get('offset'))
  const offset = Number.isSafeInteger(page) && page >= 0 ? page : 0
  return (
    <section className="article portal-flow work-read-region library-catalog">
      <h1>{t('nav.library')}</h1>
      <LibraryList key={offset} offset={offset} />
    </section>
  )
}

function LibraryList({ offset }: { offset: number }) {
  const load = useCallback(
    (signal: AbortSignal) => bff.articles(offset, signal),
    [offset],
  )
  const { state, reload } = useBffQuery(load)
  if (state.status === 'loading') return <LoadingState />
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const { items, total, limit } = state.data
  return (
    <div className="portal-flow" data-reveal>
      {items.length === 0 ? (
        <p>{t('library.empty')}</p>
      ) : (
        <ul className="material-list">
          {items.map((article) => (
            <li key={article.slug}>
              <h2>
                <Link to={'/library/' + encodeURIComponent(article.slug)}>
                  {article.title}
                </Link>
              </h2>
              <p>{article.summary}</p>
            </li>
          ))}
        </ul>
      )}
      {(offset > 0 || offset + limit < total) && (
        <nav className="portal-actions" aria-label={t('library.pagination')}>
          {offset > 0 && (
            <Link to={'?offset=' + Math.max(0, offset - limit)}>
              {t('library.previous')}
            </Link>
          )}
          {offset + limit < total && (
            <Link to={'?offset=' + (offset + limit)}>{t('library.next')}</Link>
          )}
        </nav>
      )}
    </div>
  )
}

export function ArticlePage() {
  const { slug = '' } = useParams()
  return <ArticleContent key={slug} slug={slug} />
}

function ArticleContent({ slug }: { slug: string }) {
  const load = useCallback(
    (signal: AbortSignal) => bff.article(slug, signal),
    [slug],
  )
  const { state, reload } = useBffQuery(load)
  return (
    <article className="article article--reader portal-flow work-read-region">
      <div className="reader-toolbar">
        <ContextLink to="/library">{t('nav.library')}</ContextLink>
        {state.status === 'success' && <ArticleAdminInfo slug={slug} />}
      </div>
      {state.status === 'success' ? (
        <div className="portal-flow" data-reveal>
          <ReviewedMaterial
            material={state.data}
            summary={state.data.summary}
          />
        </div>
      ) : state.status === 'loading' ? (
        <LoadingState />
      ) : (
        <RequestStatus {...state} onRetry={reload} />
      )}
    </article>
  )
}

function ArticleAdminInfo({ slug }: { slug: string }) {
  const { state } = usePortalPrincipal()
  if (state.status !== 'success' || !state.data.roles.includes('admin'))
    return null

  const session = state.data.session_id
  return <ArticleMaterialId key={session} slug={slug} session={session} />
}

function ArticleMaterialId({
  slug,
  session,
}: {
  slug: string
  session: string
}) {
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.articleMaterialId(slug, session, signal),
      [slug, session],
    ),
  )
  // A BFF without the lookup endpoint simply shows no admin tools.
  if (
    state.status === 'error' &&
    state.error instanceof BffError &&
    state.error.status === 404
  )
    return null
  if (state.status === 'error') {
    return (
      <RequestStatus
        {...state}
        errorMessage="Не удалось получить UUID материала."
        onRetry={reload}
      />
    )
  }
  if (state.status !== 'success') return null

  return (
    <div
      className="reader-toolbar__admin"
      role="group"
      aria-label="Действия администратора"
    >
      <span className="reader-toolbar__id">
        <span>UUID материала</span> <code>{state.data.material_id}</code>
      </span>
      <ContextLink
        direction="forward"
        to={
          adminPath() +
          '?material=' +
          encodeURIComponent(state.data.material_id)
        }
      >
        Открыть в редакции
      </ContextLink>
    </div>
  )
}
