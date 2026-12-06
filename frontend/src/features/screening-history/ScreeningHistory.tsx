import { useCallback, useState } from 'react'
import { Link } from 'react-router'
import { bff } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { resultRoute } from '@shared/routes'
import { RequestStatus } from '@shared/ui/RequestStatus'

export function ScreeningHistory({ session }: { session: string }) {
  const [offset, setOffset] = useState(0)
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => bff.history(session, offset, signal),
      [session, offset],
    ),
  )
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const page = state.data
  if (page.total === 0)
    return <p className="work-muted">{t('cabinet.noResults')}</p>
  return (
    <>
      <ol className="work-list" start={offset + 1}>
        {page.items.map((result, index) => (
          <li
            className="work-list__row work-panel__head"
            key={resultRoute(result)}
          >
            <Link to={resultRoute(result)}>
              {t('cabinet.result', {
                number: String(offset + index + 1),
                version: String(result.version),
              })}
            </Link>
            {result.scoring_complete && result.score !== null && (
              <span className="work-muted">
                {t('result.score', { score: String(result.score) })}
              </span>
            )}
          </li>
        ))}
      </ol>
      {(offset > 0 || offset + page.limit < page.total) && (
        <div className="work-actions">
          {offset > 0 && (
            <button
              type="button"
              onClick={() => setOffset(Math.max(0, offset - page.limit))}
            >
              {t('library.previous')}
            </button>
          )}
          {offset + page.limit < page.total && (
            <button
              type="button"
              onClick={() => setOffset(offset + page.limit)}
            >
              {t('library.next')}
            </button>
          )}
        </div>
      )}
    </>
  )
}
