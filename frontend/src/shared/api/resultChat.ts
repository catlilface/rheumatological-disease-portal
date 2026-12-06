import { resultRoute } from '../routes'
import { bff, BffError } from './client'
import type { ResultRef } from './contracts'
import { notifySessionChange, onSessionChange } from './sessionChange'

type ChatTurn = {
  conversation_id: string
  request_id: string
  expected_revision: number
  message: string
}
type Progress = { type: 'state' | 'delta' | 'thinking'; text: string }
type Answer = {
  type: 'completed' | 'rejected'
  text: string
  revision: number
  safety_refusal?: boolean
}

export function uuidV7() {
  // Keep the random bits and RFC variant, replacing the timestamp and version.
  const time = Date.now().toString(16).padStart(12, '0')
  return `${time.slice(0, 8)}-${time.slice(8)}-7${crypto.randomUUID().slice(15)}`
}

export async function streamResultChat(
  ref: ResultRef,
  session: string,
  turn: ChatTurn,
  lifetime: AbortSignal,
  onProgress: (frame: Progress) => void,
): Promise<Answer> {
  const invalidated = new AbortController()
  const unsubscribe = onSessionChange(() => invalidated.abort())
  const signal = AbortSignal.any([lifetime, invalidated.signal])
  try {
    // The HTTP client can refresh HttpOnly cookies; a WS handshake alone can't.
    const principal = await bff.principal(signal)
    signal.throwIfAborted()
    if (
      (principal.kind !== 'member' && principal.kind !== 'staff') ||
      principal.session_id !== session
    ) {
      notifySessionChange()
      throw new BffError('SESSION_CHANGED', 409)
    }
    const url = new URL(
      '/api/v1' + resultRoute(ref) + '/explanation/chat',
      window.location.origin,
    )
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    return await readTurn(new WebSocket(url), signal, turn, onProgress)
  } catch (error) {
    if (
      !signal.aborted &&
      error instanceof BffError &&
      error.code === 'SESSION_REQUIRED'
    )
      notifySessionChange()
    throw error
  } finally {
    unsubscribe()
  }
}

function readTurn(
  socket: WebSocket,
  signal: AbortSignal,
  turn: ChatTurn,
  onProgress: (frame: Progress) => void,
) {
  return new Promise<Answer>((resolve, reject) => {
    const listeners = new AbortController()
    const options = { signal: listeners.signal }
    function finish() {
      listeners.abort()
      socket.close()
    }
    function fail(error: unknown) {
      finish()
      reject(error)
    }
    function disconnected() {
      fail(
        new Error(
          'Соединение с чатом прервано. Проверьте подключение и повторите запрос.',
        ),
      )
    }
    signal.addEventListener('abort', () => fail(signal.reason), options)
    socket.addEventListener(
      'open',
      () => {
        try {
          socket.send(JSON.stringify(turn))
        } catch {
          disconnected()
        }
      },
      { ...options, once: true },
    )
    socket.addEventListener('error', disconnected, options)
    socket.addEventListener('close', disconnected, options)
    socket.addEventListener(
      'message',
      ({ data }) => {
        try {
          const frame = JSON.parse(data)
          if (typeof frame?.text === 'string') {
            switch (frame.type) {
              case 'state':
              case 'delta':
              case 'thinking':
                onProgress({ type: frame.type, text: frame.text })
                return
              case 'error':
                fail(
                  new Error(
                    frame.text ||
                      'Не удалось получить ответ. Попробуйте ещё раз.',
                  ),
                )
                return
              case 'completed':
              case 'rejected':
                if (
                  !Number.isSafeInteger(frame.revision) ||
                  frame.revision < 0 ||
                  (frame.safety_refusal !== undefined &&
                    typeof frame.safety_refusal !== 'boolean')
                )
                  break
                finish()
                resolve({
                  type: frame.type,
                  text: frame.text,
                  revision: frame.revision,
                  safety_refusal: frame.safety_refusal,
                })
                return
            }
          }
        } catch {
          /* Malformed frames must not advance the conversation. */
        }
        fail(new Error('Сервис прислал некорректный ответ. Повторите запрос.'))
      },
      options,
    )
  })
}
