import { useCallback, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { bff, BffError, type Command } from '@shared/api/client'
import type {
  AnswerValue,
  Operation,
  Question,
  Screening,
  Survey,
} from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { usePortalPrincipal } from '@shared/api/usePortalPrincipal'
import { ScreeningHistory } from '../../../features/screening-history/ScreeningHistory'
import { t, type MessageKey } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { resultRoute } from '@shared/routes'
import { ScreeningAction } from './ScreeningFeedback'
import { LoadingState } from '@shared/ui/Workspace'

async function loadIntroSurvey(
  signal: AbortSignal,
  id: string,
  weights?: string,
) {
  const survey = await bff.survey(signal, id, weights)
  if (
    survey?.confirmation_text !== t('screening.confirmation') ||
    typeof survey.disclaimer !== 'string' ||
    !survey.disclaimer.trim() ||
    typeof survey.disclaimer_version !== 'string' ||
    !survey.disclaimer_version.trim()
  ) {
    throw new BffError('INVALID_RESPONSE')
  }
  return survey
}

export function ScreeningPage() {
  const [params] = useSearchParams()
  const id = params.get('survey_id') ?? 'current',
    weights = params.get('weights_version') ?? undefined
  const { state, reload } = useBffQuery(
    useCallback(
      (signal: AbortSignal) => loadIntroSurvey(signal, id, weights),
      [id, weights],
    ),
  )
  return (
    <section className="article portal-flow work-read-region">
      <h1>{t('nav.screening')}</h1>
      {state.status === 'success' ? (
        <div className="portal-flow" data-reveal>
          <StartScreening
            key={JSON.stringify([
              state.data.survey_id,
              state.data.weights_version,
              state.data.disclaimer_version,
            ])}
            survey={state.data}
            reload={reload}
          />
        </div>
      ) : state.status === 'error' &&
        state.error instanceof BffError &&
        state.error.status === 404 ? (
        <p>Опубликованной анкеты пока нет.</p>
      ) : state.status === 'error' ? (
        <RequestStatus
          {...state}
          errorMessage={t('screening.loadError')}
          onRetry={reload}
        />
      ) : (
        <LoadingState>{t('screening.loading')}</LoadingState>
      )}
      <section className="work-panel" aria-labelledby="screening-history">
        <h2 id="screening-history">Прошлые результаты</h2>
        <PastResults />
      </section>
    </section>
  )
}

function PastResults() {
  const { state, reload } = usePortalPrincipal()
  if (
    (state.status === 'success' && state.data.kind === 'guest') ||
    (state.status === 'error' &&
      state.error instanceof BffError &&
      state.error.code === 'SESSION_REQUIRED')
  ) {
    return (
      <p>
        <Link to="/cabinet">Войдите в личный кабинет</Link>, чтобы увидеть свои
        результаты.
      </p>
    )
  }
  if (state.status !== 'success')
    return <RequestStatus {...state} onRetry={reload} />
  const user = state.data
  if (user.kind !== 'member' || !user.roles.includes('patient'))
    return <p>История доступна только пациентам.</p>
  if (!user.has_medical_consent)
    return (
      <p>
        Чтобы открыть историю, подтвердите согласие на обработку медицинских
        данных в <Link to="/cabinet">личном кабинете</Link>.
      </p>
    )
  return <ScreeningHistory key={user.session_id} session={user.session_id} />
}

function StartScreening({
  survey,
  reload,
}: {
  survey: Survey
  reload: () => void
}) {
  const [accepted, setAccepted] = useState(false)
  const command = useBffCommand<void>()
  const navigate = useNavigate()

  function start() {
    if (!accepted || command.state.status !== 'idle') return

    const ensureSession = bff.ensureSession()
    const submit = bff.start({
      survey_id: survey.survey_id,
      weights_version: survey.weights_version,
      disclaimer_version: survey.disclaimer_version,
      disclaimer_accepted: true,
    })
    let sessionReady = false
    void command.run(async (signal, pending) => {
      if (!sessionReady) {
        const principal = await ensureSession(signal, pending)
        if (principal.kind === 'staff')
          throw new BffError('SCREENING_STAFF_SESSION', 403)
        sessionReady = true
      }
      signal.throwIfAborted()
      const operation = await submit(signal, pending)
      const screening = operation.resources.find(
        ({ resource_type }) => resource_type === 'screening',
      )
      if (!screening) throw new BffError('INVALID_RESPONSE')
      signal.throwIfAborted()
      navigate('/screening/' + encodeURIComponent(screening.resource_id))
    })
  }

  return (
    <>
      <p>{t('screening.intro')}</p>
      <p>{survey.disclaimer}</p>
      {survey.thresholds_status === 'draft' && <p>{t('screening.draft')}</p>}
      <label className="screening-choice">
        <input
          type="checkbox"
          checked={accepted}
          disabled={command.busy || command.retryable}
          onChange={(event) => setAccepted(event.target.checked)}
        />
        <span>{survey.confirmation_text}</span>
      </label>
      <ScreeningAction
        label="screening.start"
        busyLabel="screening.starting"
        busy={command.busy}
        disabled={!accepted || command.state.status !== 'idle'}
        onClick={start}
      />
      {command.state.status === 'error' && (
        <RequestStatus
          {...command.state}
          errorMessage={t('screening.startError')}
          onRetry={command.retryable ? command.retry : reload}
        />
      )}
    </>
  )
}

export function ScreeningSessionPage() {
  const { screeningId = '' } = useParams()
  return (
    <section className="article portal-flow work-read-region">
      <h1>{t('nav.screening')}</h1>
      <ScreeningSession key={screeningId} id={screeningId} />
    </section>
  )
}

function ScreeningSession({ id }: { id: string }) {
  const load = useCallback(
    async (signal: AbortSignal) => {
      const session = await bff.screening(id, signal)
      const survey = await bff.survey(
        signal,
        session.survey_id,
        session.weights_version,
      )
      return { session, survey }
    },
    [id],
  )
  const { state, reload } = useBffQuery(load)
  if (state.status === 'error')
    return (
      <RequestStatus
        {...state}
        errorMessage={t('screening.loadError')}
        onRetry={reload}
      />
    )
  if (state.status !== 'success')
    return <LoadingState>{t('screening.loading')}</LoadingState>
  return (
    <div className="portal-flow" data-reveal>
      <Questionnaire
        initial={state.data.session}
        survey={state.data.survey}
        reload={reload}
      />
    </div>
  )
}

type ScreeningChange =
  | 'continue'
  | 'complete'
  | 'abandon'
  | { questionCode: string; value: AnswerValue }

const changeError: Record<
  'answer' | Extract<ScreeningChange, string>,
  MessageKey
> = {
  answer: 'screening.answerError',
  continue: 'screening.continueError',
  complete: 'screening.completeError',
  abandon: 'screening.abandonError',
}

function Questionnaire({
  initial,
  survey,
  reload,
}: {
  initial: Screening
  survey: Survey
  reload: () => void
}) {
  const [session, setSession] = useState(initial)
  const [confirmAbandon, setConfirmAbandon] = useState(false)
  const [action, setAction] = useState<ScreeningChange | null>(null)
  const command = useBffCommand<void>()
  const navigate = useNavigate()
  const answers = new Map(
    session.answers.map(({ question_code, value }) => [question_code, value]),
  )
  const revision = { expected_session_version: session.version }
  const locked = command.busy || command.state.status === 'error'
  const answerAction = typeof action === 'object' ? action : null
  const pendingAnswer = command.busy ? answerAction : null
  const error = command.state.status === 'error' && (
    <RequestStatus
      {...command.state}
      errorMessage={t(
        changeError[typeof action === 'string' ? action : 'answer'],
      )}
      onRetry={command.retryable ? command.retry : reload}
    />
  )

  function change(action: ScreeningChange, submit: Command<Operation>) {
    if (locked) return
    setAction(action)
    void command.run(async (signal, pending) => {
      await submit(signal, pending)
      const next = await bff.screening(session.screening_id, signal)
      signal.throwIfAborted()
      setSession(next)
      if (next.status === 'completed' && next.result)
        navigate(resultRoute(next.result))
    })
  }

  return (
    <>
      <p>{session.disclaimer}</p>
      {session.interrupted_by_red_flag && (
        <p role="alert">{survey.urgent_notice}</p>
      )}
      {session.result && (
        <Link to={resultRoute(session.result)}>
          {t('screening.viewResult')}
        </Link>
      )}
      {session.status === 'in_progress' ? (
        session.interrupted_by_red_flag ? (
          <ScreeningAction
            label="screening.continue"
            busyLabel="screening.continuing"
            busy={command.busy && action === 'continue'}
            disabled={locked}
            onClick={() =>
              change(
                'continue',
                bff.continueScreening(session.screening_id, revision),
              )
            }
          />
        ) : (
          <>
            {survey.blocks.map((block) => (
              <div className="portal-flow" key={block.code}>
                <h2>{block.title}</h2>
                {block.questions.map((question) => {
                  const saving = pendingAnswer?.questionCode === question.code
                  return (
                    <div className="screening-question" key={question.code}>
                      <QuestionField
                        question={question}
                        disabled={locked}
                        saving={saving}
                        answer={
                          saving
                            ? pendingAnswer.value
                            : answers.get(question.code)
                        }
                        onAnswer={(value) =>
                          change(
                            { questionCode: question.code, value },
                            bff.answer(session.screening_id, {
                              ...revision,
                              question_code: question.code,
                              value,
                            }),
                          )
                        }
                      />
                      {saving && (
                        <span
                          className="screening-question__progress"
                          role="status"
                        >
                          <span
                            className="screening-feedback__spinner"
                            aria-hidden="true"
                          />
                          <span className="screening-feedback__sr-only">
                            {t('screening.saving')}
                          </span>
                        </span>
                      )}
                      {answerAction?.questionCode === question.code && error}
                    </div>
                  )
                })}
              </div>
            ))}
          </>
        )
      ) : (
        <p>
          {t(
            session.status === 'completed'
              ? 'screening.completed'
              : 'screening.abandoned',
          )}
        </p>
      )}
      {session.status === 'in_progress' && (
        <div>
          <ScreeningAction
            label="screening.complete"
            busyLabel="screening.completing"
            busy={command.busy && action === 'complete'}
            disabled={
              locked ||
              (!session.result &&
                survey.blocks.some(({ questions }) =>
                  questions.some((q) => q.required && !answers.has(q.code)),
                ))
            }
            onClick={() =>
              change('complete', bff.complete(session.screening_id, revision))
            }
          />
          {confirmAbandon ? (
            <>
              <p>После прекращения изменить ответы будет нельзя.</p>
              <ScreeningAction
                label="screening.confirmAbandon"
                busyLabel="screening.abandoning"
                busy={command.busy && action === 'abandon'}
                disabled={locked}
                onClick={() =>
                  change('abandon', bff.abandon(session.screening_id, revision))
                }
              />
              <button
                type="button"
                disabled={locked}
                onClick={() => setConfirmAbandon(false)}
              >
                Отмена
              </button>
            </>
          ) : (
            <button
              type="button"
              disabled={locked}
              onClick={() => setConfirmAbandon(true)}
            >
              Прекратить прохождение
            </button>
          )}
        </div>
      )}
      {!answerAction && error}
    </>
  )
}

function QuestionField({
  question,
  answer,
  disabled,
  saving,
  onAnswer,
}: {
  question: Question
  answer: AnswerValue | undefined
  disabled: boolean
  saving: boolean
  onAnswer: (value: AnswerValue) => void
}) {
  const options =
    question.type === 'boolean'
      ? [
          { value: true, label: t('screening.yes') },
          { value: false, label: t('screening.no') },
        ]
      : question.options
  return (
    <fieldset
      className="screening-question__field"
      disabled={disabled}
      aria-busy={saving}
    >
      <legend>
        {question.text}
        {question.required && ' *'}
      </legend>
      {options.map(({ value, label }) => (
        <label className="screening-choice" key={String(value)}>
          <input
            type="radio"
            name={question.code}
            checked={answer === value}
            onChange={() => onAnswer(value)}
          />
          <span>{label}</span>
        </label>
      ))}
    </fieldset>
  )
}
