import {
  Children,
  createElement,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import Markdown, { type MarkdownToJSX } from 'markdown-to-jsx/react'
import { BffError } from '@shared/api/client'
import type { ResultRef } from '@shared/api/contracts'
import { streamResultChat, uuidV7 } from '@shared/api/resultChat'
import { useBffCommand } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { RequestStatus } from '@shared/ui/RequestStatus'
import './result-chat.css'

type Pair = { id: string; question: string; answer: string; thinking?: string }
type Preview = {
  question: string
  state: string
  thinking: string
  delta: string
}

const stages = new Map([
  ['preparing', 'Изучаем результат…'],
  ['generating', 'Готовим ответ…'],
  ['validating', 'Проверяем ответ…'],
])

function Reasoning({ text }: { text?: string }) {
  return text ? (
    <details>
      <summary>Ход рассуждений</summary>
      <p>{text}</p>
    </details>
  ) : null
}

const answerOptions = {
  disableParsingRawHTML: true,
  forceBlock: true,
  forceWrapper: true,
  // Message URLs are untrusted: keep their labels without links or remote images.
  overrides: {
    a: ({ children }: { children?: ReactNode }) => <>{children}</>,
    img: ({ alt }: { alt?: string }) => <>{alt}</>,
  },
}
// Markdown can extend an existing text node mid-word. Keep its previously
// rendered spans mounted so only the appended text starts an animation.
function StreamingText({ text }: { text: string }) {
  const [shown, setShown] = useState(() => ({ text, parts: [text] }))
  if (shown.text !== text) {
    setShown({
      text,
      parts: text.startsWith(shown.text)
        ? [...shown.parts, text.slice(shown.text.length)]
        : [text],
    })
  }
  return shown.parts.map((part, index) => (
    <span key={index} className="result-chat__token">
      {part}
    </span>
  ))
}

const previewOptions: MarkdownToJSX.Options = {
  ...answerOptions,
  optimizeForStreaming: true,
  createElement: (tag, props, ...children) => {
    if (!children.length) return createElement(tag, props)
    return createElement(
      tag,
      props,
      Children.map(children, (child) =>
        typeof child === 'string' ? <StreamingText text={child} /> : child,
      ),
    )
  },
}

function Answer({
  text,
  streaming = false,
}: {
  text: string
  streaming?: boolean
}) {
  return (
    <Markdown
      className="result-chat__answer"
      options={streaming ? previewOptions : answerOptions}
    >
      {text}
    </Markdown>
  )
}

function Exchange({ question, answer, thinking }: Pair) {
  return (
    <>
      <p className="result-chat__question">{question}</p>
      <Answer text={answer} />
      <Reasoning text={thinking} />
    </>
  )
}

export function ResultChat({
  result,
  session,
}: {
  result: ResultRef
  session: string
}) {
  const panelId = useId()
  const [open, setOpen] = useState(false)
  const [conversation] = useState(uuidV7)
  const [revision, setRevision] = useState(0)
  const [history, setHistory] = useState<Pair[]>([])
  const [notice, setNotice] = useState<Pair>()
  const [preview, setPreview] = useState<Preview>()
  const [draft, setDraft] = useState('')
  const command = useBffCommand<void>()
  // A lost completion may already be committed: replay its ID before advancing.
  const turnPending = command.busy || command.retryable
  const heading = useRef<HTMLHeadingElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const follow = useRef(true)

  useLayoutEffect(() => {
    if (open) heading.current?.focus()
  }, [open])
  useLayoutEffect(() => {
    const el = scroll.current
    if (el && follow.current) el.scrollTop = el.scrollHeight
  }, [history, notice, preview, open, command.state.status])

  function send(message: string) {
    if (!message || turnPending) return
    const turn = {
      conversation_id: conversation,
      request_id: uuidV7(),
      expected_revision: revision,
      message,
    }
    setDraft('')
    void command.run(async (signal) => {
      follow.current = true
      setNotice(undefined)
      const initial = {
        question: message,
        state: 'Подключаемся к чату…',
        delta: '',
        thinking: '',
      }
      let live = initial
      setPreview(live)
      const answer = await streamResultChat(
        result,
        session,
        turn,
        signal,
        ({ type, text }) => {
          live = {
            ...live,
            [type]: type === 'state' ? text : live[type] + text,
          }
          setPreview(live)
        },
      ).catch((error: unknown) => {
        if (!signal.aborted) setPreview(initial)
        throw error
      })
      if (signal.aborted) return
      const pair = {
        id: turn.request_id,
        question: message,
        answer: answer.text,
        thinking:
          answer.type === 'completed' && !answer.safety_refusal
            ? live.thinking
            : undefined,
      }
      setRevision(answer.revision)
      setPreview(undefined)
      if (answer.type === 'rejected') setNotice(pair)
      else setHistory((entries) => [...entries, pair])
    })
  }

  return createPortal(
    <div className="result-chat portal-flow">
      {open && (
        <section
          className="result-chat__panel"
          id={panelId}
          aria-labelledby={`${panelId}-title`}
        >
          <header>
            <h2 ref={heading} tabIndex={-1} id={`${panelId}-title`}>
              {t('result.explanation')}
            </h2>
            <p>
              Чат с ИИ ·{' '}
              {t('result.version', { version: String(result.version) })}. Ответы
              не заменяют консультацию врача.
            </p>
          </header>
          <div
            className="result-chat__messages"
            ref={scroll}
            onScroll={(e) => {
              const el = e.currentTarget
              follow.current =
                el.scrollHeight - el.scrollTop - el.clientHeight < 40
            }}
          >
            <div role="log" aria-label="История чата">
              {history.map((pair) => (
                <Exchange key={pair.id} {...pair} />
              ))}
            </div>
            {notice && (
              <div role="status">
                <Exchange {...notice} />
              </div>
            )}
            {preview && (
              <div>
                <p className="result-chat__question">{preview.question}</p>
                {command.busy && (
                  <>
                    <p className="work-muted" role="status">
                      {stages.get(preview.state) ?? preview.state}
                    </p>
                    <Reasoning text={preview.thinking} />
                    {preview.delta && <Answer text={preview.delta} streaming />}
                  </>
                )}
              </div>
            )}
            {command.state.status === 'error' && (
              <RequestStatus
                {...command.state}
                errorMessage={
                  command.state.error instanceof Error &&
                  !(command.state.error instanceof BffError)
                    ? command.state.error.message
                    : 'Не удалось подключиться к чату. Проверьте подключение и повторите запрос.'
                }
                onRetry={command.retryable ? command.retry : undefined}
              />
            )}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              send(draft.trim())
            }}
          >
            <label htmlFor={`${panelId}-input`}>Ваш вопрос</label>
            <input
              id={`${panelId}-input`}
              value={draft}
              maxLength={8000}
              autoComplete="off"
              onChange={(e) => setDraft(e.target.value)}
            />
            <button disabled={turnPending || !draft.trim()}>Отправить</button>
          </form>
        </section>
      )}
      <button
        className="result-chat__toggle"
        type="button"
        aria-controls={open ? panelId : undefined}
        aria-expanded={open}
        onClick={(e) => {
          setOpen(!open)
          if (!open && command.state.status === 'idle')
            send(
              'Я хочу получить пояснения по результатам моего прохождения анкеты. Что означают баллы анкеты?',
            )
          if (open) e.currentTarget.focus()
        }}
      >
        {open
          ? 'Свернуть чат'
          : command.state.status === 'idle'
            ? t('result.explain')
            : 'Открыть чат'}
      </button>
    </div>,
    document.querySelector('.page') ?? document.body,
  )
}
