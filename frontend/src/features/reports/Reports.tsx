import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useLocation } from 'react-router'
import { bff, BffError } from '@shared/api/client'
import type {
  Operation,
  ResultRef,
  ReportSpec,
  ReportSection,
} from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { LoadingState } from '@shared/ui/Workspace'
import './reports.css'

function resource(op: Operation, type: string) {
  const id = op.resources.find((x) => x.resource_type === type)?.resource_id
  if (!id) throw new BffError('INVALID_RESPONSE')
  return encodeURIComponent(id)
}
export function CreateReport({
  result,
  session,
}: {
  result?: ResultRef
  session?: string
}) {
  const navigate = useNavigate()
  const task = useBffCommand<void>()
  const [from, setFrom] = useState(''),
    [to, setTo] = useState('')
  const [sections, setSections] = useState<ReportSection[]>(['diary'])
  const labels = {
    diary: 'Дневник',
    medications: 'Лекарства',
    intakes: 'Приёмы',
  }
  return (
    <form
      className="portal-flow"
      onSubmit={(e) => {
        e.preventDefault()
        const spec: ReportSpec = result
          ? {
              kind: 'screening',
              result: { result_id: result.result_id, version: result.version },
            }
          : { kind: 'doctor', from_date: from, to_date: to, sections }
        const send = bff.createReport(spec, session)
        void task.run(async (signal, pending) => {
          const op = await send(signal, pending)
          if (!signal.aborted) navigate('/reports/' + resource(op, 'report'))
        })
      }}
    >
      <fieldset className="report-fields" disabled={task.busy}>
        <legend>{result ? 'Результат в PDF' : 'Отчёт для врача'}</legend>
        {!result && (
          <>
            <label>
              С{' '}
              <input
                type="date"
                required
                value={from}
                max={to || undefined}
                onChange={(e) => setFrom(e.target.value)}
              />
            </label>
            <label>
              По{' '}
              <input
                type="date"
                required
                min={from || undefined}
                value={to}
                onChange={(e) => setTo(e.target.value)}
              />
            </label>
            {(Object.keys(labels) as ReportSection[]).map((s) => (
              <label key={s}>
                <input
                  type="checkbox"
                  checked={sections.includes(s)}
                  onChange={(e) =>
                    setSections(
                      e.target.checked
                        ? [...sections, s]
                        : sections.filter((x) => x !== s),
                    )
                  }
                />
                {labels[s]}
              </label>
            ))}
          </>
        )}
        <button disabled={!result && !sections.length}>Подготовить PDF</button>
      </fieldset>
      <RequestStatus
        {...task.state}
        onRetry={task.retryable ? task.retry : undefined}
      />
    </form>
  )
}

export function ReportPage() {
  const { id = '', share = '' } = useParams()
  return <ReportView key={id + ':' + share} id={id} share={share} />
}
function ReportView({ id, share }: { id: string; share: string }) {
  const navigate = useNavigate()
  const report = useBffQuery(
    useCallback((s: AbortSignal) => bff.report(id, s), [id]),
  )
  const action = useBffCommand<void>()
  const path = '/reports/' + encodeURIComponent(id)
  return (
    <section className="article portal-flow work-read-region">
      <h1>Готовый отчёт</h1>
      {report.state.status === 'success' ? (
        <div className="portal-flow report-share" data-reveal>
          <ReportDownload id={id} />
          {report.state.data.specification.kind === 'doctor' &&
            (share ? (
              <SharePanel id={id} share={share} />
            ) : (
              <button
                disabled={action.busy}
                onClick={() => {
                  const send = bff.issueShare(id)
                  void action.run(async (s, p) => {
                    const op = await send(s, p)
                    if (!s.aborted)
                      navigate(path + '/shares/' + resource(op, 'share'))
                  })
                }}
              >
                Создать временную ссылку для врача
              </button>
            ))}
        </div>
      ) : report.state.status === 'loading' ? (
        <LoadingState />
      ) : (
        <RequestStatus {...report.state} onRetry={report.reload} />
      )}
      <RequestStatus
        {...action.state}
        onRetry={action.retryable ? action.retry : undefined}
      />
    </section>
  )
}
function ReportDownload({ id }: { id: string }) {
  const task = useBffCommand<void>()
  const objectUrl = useRef<string>(null)

  useEffect(
    () => () => {
      if (objectUrl.current) URL.revokeObjectURL(objectUrl.current)
    },
    [],
  )

  const consentRequired =
    task.state.status === 'error' &&
    task.state.error instanceof BffError &&
    task.state.error.code === 'CONSENT_REQUIRED'

  return (
    <>
      <button
        type="button"
        disabled={task.busy}
        onClick={() =>
          void task.run(async (signal) => {
            const blob = await bff.downloadReport(id, signal)
            if (signal.aborted) return
            if (objectUrl.current) URL.revokeObjectURL(objectUrl.current)
            objectUrl.current = URL.createObjectURL(blob)
            const link = document.createElement('a')
            link.href = objectUrl.current
            link.download = 'report-' + id + '.pdf'
            link.click()
          })
        }
      >
        Скачать PDF
      </button>
      <RequestStatus {...task.state} />
      {consentRequired && <Link to="/cabinet">Перейти в личный кабинет</Link>}
    </>
  )
}
function SharePanel({ id, share }: { id: string; share: string }) {
  const query = useBffQuery(
    useCallback((s: AbortSignal) => bff.share(id, share, s), [id, share]),
  )
  const revoke = useBffCommand<Operation>()
  if (revoke.state.status === 'success')
    return <p role="status">Ссылка отозвана.</p>
  return (
    <div className="portal-flow report-share">
      {query.state.status === 'success' ? (
        <>
          <label>
            Ссылка на один PDF
            <input
              readOnly
              value={
                window.location.origin +
                '/shared-report' +
                new URL(query.state.data.url, window.location.origin).hash
              }
              onFocus={(e) => e.target.select()}
            />
          </label>
          <p>
            Действует до{' '}
            {new Date(query.state.data.expires_at).toLocaleString('ru-RU')}.
            Любой, кто получит ссылку, сможет скачать отчёт.
          </p>
        </>
      ) : (
        <RequestStatus {...query.state} onRetry={query.reload} />
      )}
      <button
        disabled={revoke.busy}
        onClick={() => void revoke.run(bff.revokeShare(id, share))}
      >
        Отозвать ссылку
      </button>
      <RequestStatus
        {...revoke.state}
        onRetry={revoke.retryable ? revoke.retry : undefined}
      />
    </div>
  )
}

export function SharedReport() {
  const location = useLocation()
  return <RedeemFragment key={location.key} token={location.hash.slice(1)} />
}
function RedeemFragment({ token }: { token: string }) {
  useEffect(() => {
    if (window.location.hash)
      window.history.replaceState(
        window.history.state,
        '',
        window.location.pathname,
      )
  }, [])
  const task = useBffCommand<Blob>()
  const download = useRef<HTMLAnchorElement>(null)
  const blob = task.state.status === 'success' ? task.state.data : undefined
  useEffect(() => {
    if (!blob || !download.current) return
    const u = URL.createObjectURL(blob)
    download.current.href = u
    return () => URL.revokeObjectURL(u)
  }, [blob])
  return (
    <section className="article portal-flow">
      <h1>Отчёт для врача</h1>
      {!token ? (
        <p>Откройте полную ссылку, полученную от пациента.</p>
      ) : blob ? (
        <a ref={download} download="report.pdf">
          Сохранить PDF
        </a>
      ) : (
        <button
          disabled={task.busy}
          onClick={() => void task.run((s) => bff.redeemShare(token, s))}
        >
          Получить PDF
        </button>
      )}
      {task.state.status === 'error' &&
      task.state.error instanceof BffError &&
      task.state.error.status === 410 ? (
        <p role="alert">Срок ссылки истёк или доступ отозван.</p>
      ) : (
        <RequestStatus
          {...task.state}
          onRetry={task.retryable ? task.retry : undefined}
        />
      )}
    </section>
  )
}
