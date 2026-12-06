import { useCallback, type ReactNode } from 'react'
import { CreateReport } from '../../../features/reports/Reports'
import { Link, useParams } from 'react-router'
import { bff, BffError } from '@shared/api/client'
import type { Result } from '@shared/api/contracts'
import { useBffQuery } from '@shared/api/useBff'
import { usePortalPrincipal } from '@shared/api/usePortalPrincipal'
import { ResultChat } from './ResultChat'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { LoadingState } from '@shared/ui/Workspace'

export function ResultPage() {
  const { resultId = '', version = '' } = useParams()
  const { state, reload } = usePortalPrincipal()
  const user = state.status === 'success' ? state.data : undefined
  const session =
    user?.kind === 'member' || user?.kind === 'staff'
      ? user.session_id
      : undefined
  const signedOut =
    user?.kind === 'guest' ||
    (state.status === 'error' &&
      state.error instanceof BffError &&
      state.error.code === 'SESSION_REQUIRED')
  return (
    <section className="article portal-flow work-read-region">
      <h1>{t('result.title')}</h1>
      {state.status === 'loading' ? (
        <LoadingState />
      ) : (
        <ResultContent
          key={JSON.stringify([resultId, version, user?.session_id])}
          id={resultId}
          version={version}
        >
          {session ? (
            <>
              <p>
                Нажимая «Получить пояснение», вы отправляете провайдеру ИИ
                результаты анкет и медицинские сведения из кабинета: диагноз,
                препараты, отметки о приёме и показатели дневника. Имя,
                контакты, СНИЛС и заметки из кабинета не передаются. Провайдер
                также видит сообщения чата — не указывайте в них персональные
                данные.
              </p>
              <ResultChat
                session={session}
                result={{ result_id: resultId, version: Number(version) }}
              />
            </>
          ) : signedOut ? (
            <p>
              Чат об этом результате доступен после входа.{' '}
              <Link to="/cabinet">Войти в личный кабинет</Link>
            </p>
          ) : (
            <RequestStatus {...state} onRetry={reload} />
          )}
        </ResultContent>
      )}
    </section>
  )
}

const riskLabels = {
  low: 'result.low',
  medium: 'result.medium',
  high: 'result.high',
  red_flag: 'result.redFlag',
} as const

function ResultContent({
  id,
  version,
  children,
}: {
  id: string
  version: string
  children: ReactNode
}) {
  const load = useCallback(
    (signal: AbortSignal) =>
      bff.result({ result_id: id, version: Number(version) }, signal),
    [id, version],
  )
  const { state, reload } = useBffQuery(load)
  if (state.status === 'loading') return <LoadingState />
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const result: Result = state.data
  return (
    <div className="portal-flow" data-reveal>
      {result.thresholds_status === 'draft' && <p>{t('screening.draft')}</p>}
      <p role={result.red_flag ? 'alert' : undefined}>
        {t(riskLabels[result.risk_level])}
      </p>
      <p>{result.disclaimer}</p>
      <p>{t('result.version', { version: String(result.version) })}</p>
      {result.scoring_complete && result.score !== null && (
        <p>{t('result.score', { score: String(result.score) })}</p>
      )}
      {!result.scoring_complete && (
        <p>Анкета заполнена не полностью. Итоговый балл не рассчитан.</p>
      )}
      {result.contributing_answers.length > 0 && (
        <details>
          <summary>Ответы, учтённые в расчёте</summary>
          <ul>
            {result.contributing_answers.map((answer) => (
              <li key={answer.question_code}>
                {answer.label}: {answer.weighted_score}
              </li>
            ))}
          </ul>
        </details>
      )}
      <ul>
        {result.recommendations.map(({ code, text }) => (
          <li key={code}>{text}</li>
        ))}
      </ul>
      <Link to="/doctor">{t('nav.doctor')}</Link>
      <CreateReport result={result} />
      {children}
    </div>
  )
}
