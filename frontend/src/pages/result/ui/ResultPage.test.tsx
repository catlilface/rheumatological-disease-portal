import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { notifySessionChange } from '@shared/api/sessionChange'
import { ResultPage } from './ResultPage'

const id = '01980000-0000-7000-8000-000000000001'
const path = `/results/${id}/versions/2`
const nextVersionPath = `/results/${id}/versions/3`
const sessionPath = '/api/v1/auth/session'
const v7 = /^[\da-f]{8}-[\da-f]{4}-7[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/

class Socket extends EventTarget {
  static all: Socket[] = []
  readonly send = vi.fn<(message: string) => void>()
  readonly close = vi.fn()
  readonly url: string
  constructor(url: string | URL) {
    super()
    this.url = String(url)
    Socket.all.push(this)
  }
  frame(data: object) {
    act(() =>
      this.dispatchEvent(
        new MessageEvent('message', { data: JSON.stringify(data) }),
      ),
    )
  }
}

beforeEach(() => {
  Socket.all = []
  vi.stubGlobal('WebSocket', Socket)
})
afterEach(() => vi.unstubAllGlobals())

function mount(kind = 'member') {
  const user = { kind, roles: [], session_id: 'session-a' }
  const auth = vi.fn(async () => Response.json(user))
  const fetcher = vi.fn(async (url: string) => {
    if (url === sessionPath) return auth()
    if (url === sessionPath + '/refresh') return Response.json({})
    if (url === '/api/v1' + path || url === '/api/v1' + nextVersionPath)
      return Response.json({
        result_id: id,
        version: Number(url.split('/').at(-1)),
        risk_level: 'low',
        scoring_complete: true,
        score: 1,
        disclaimer: 'Не является диагнозом.',
        contributing_answers: [],
        recommendations: [],
      })
    throw new Error('Unexpected HTTP request: ' + url)
  })
  vi.stubGlobal('fetch', fetcher)
  const router = createMemoryRouter(
    [{ path: '/results/:resultId/versions/:version', element: <ResultPage /> }],
    { initialEntries: [path] },
  )
  const view = render(<RouterProvider router={router} />)
  return { ...view, user, fetcher, auth, router }
}

const launch = () => screen.findByRole('button', { name: 'Получить пояснение' })
async function opened(index: number) {
  await waitFor(() => expect(Socket.all).toHaveLength(index + 1))
  const socket = Socket.all[index]
  expect(socket.send).not.toHaveBeenCalled()
  act(() => {
    socket.dispatchEvent(new Event('open'))
  })
  expect(socket.send).toHaveBeenCalledTimes(1)
  return { socket, request: JSON.parse(socket.send.mock.calls[0][0]) }
}
function ask(message: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Ваш вопрос' }), {
    target: { value: message },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
}

it('opens only on click, refreshes cookies and streams previews before displaying the canonical answer', async () => {
  const { auth, fetcher } = mount()
  const button = await launch()
  expect(Socket.all).toHaveLength(0)
  expect(fetcher.mock.calls.map(([url]) => url).sort()).toEqual(
    [sessionPath, '/api/v1' + path].sort(),
  )
  const expired = () =>
    Response.json({ code: 'SESSION_REQUIRED' }, { status: 401 })
  auth
    .mockImplementationOnce(async () => expired())
    .mockImplementationOnce(async () => expired())
  fireEvent.click(button)
  const { socket, request } = await opened(0)
  expect(fetcher.mock.calls.map(([url]) => url)).toContain(
    sessionPath + '/refresh',
  )
  expect(socket.url).toBe(
    window.location.origin.replace(/^http/, 'ws') +
      '/api/v1' +
      path +
      '/explanation/chat',
  )
  expect(request).toEqual({
    conversation_id: expect.stringMatching(v7),
    request_id: expect.stringMatching(v7),
    expected_revision: 0,
    message: expect.stringMatching(/пояснения/i),
  })
  expect(request.conversation_id).not.toBe(request.request_id)
  socket.frame({ type: 'state', text: 'generating' })
  expect(screen.getByText('Готовим ответ…')).toBeVisible()
  socket.frame({ type: 'thinking', text: 'Анализ ' })
  socket.frame({ type: 'thinking', text: 'анкеты' })
  const reasoning = screen.getByText('Анализ анкеты')
  expect(reasoning.closest('details')).not.toHaveAttribute('open')
  fireEvent.click(screen.getByText('Ход рассуждений'))
  expect(reasoning).toBeVisible()
  socket.frame({ type: 'delta', text: 'Пока ' })
  const firstToken = screen.getByText('Пока')
  socket.frame({ type: 'delta', text: 'предварительно' })
  expect(screen.getByText('Пока')).toBe(firstToken)
  expect(screen.getByText('предварительно')).toHaveClass('result-chat__token')
  socket.frame({ type: 'completed', text: 'Проверенный ответ', revision: 1 })
  expect(await screen.findByText('Проверенный ответ')).toBeVisible()
  expect(firstToken).not.toBeInTheDocument()
  expect(
    screen.getByText('Анализ анкеты').closest('details'),
  ).not.toHaveAttribute('open')
  fireEvent.click(screen.getByText('Ход рассуждений'))
  expect(screen.getByText('Анализ анкеты')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Свернуть чат' }))
  fireEvent.click(screen.getByRole('button', { name: 'Открыть чат' }))
  expect(screen.getByText('Проверенный ответ')).toBeVisible()
  expect(Socket.all).toHaveLength(1)
  ask('Поясните термин')
  const second = await opened(1)
  expect(second.request).toEqual({
    ...request,
    request_id: expect.stringMatching(v7),
    expected_revision: 1,
    message: 'Поясните термин',
  })
  expect(second.request.request_id).not.toBe(request.request_id)
  second.socket.frame({
    type: 'thinking',
    text: 'Не сохранять эти размышления',
  })
  second.socket.frame({ type: 'delta', text: 'Неоконченный ответ' })
  second.socket.frame({
    type: 'rejected',
    text: 'Не могу ответить на этот вопрос.',
    revision: 1,
  })
  expect(
    await screen.findByText('Не могу ответить на этот вопрос.'),
  ).toBeVisible()
  expect(screen.getByText('Поясните термин')).toBeVisible()
  expect(screen.queryByText('Неоконченный ответ')).not.toBeInTheDocument()
  expect(
    screen.queryByText('Не сохранять эти размышления'),
  ).not.toBeInTheDocument()
  ask('Другой вопрос')
  expect(
    screen.queryByText('Не могу ответить на этот вопрос.'),
  ).not.toBeInTheDocument()
  expect(screen.queryByText('Поясните термин')).not.toBeInTheDocument()
  expect(screen.getByText('Проверенный ответ')).toBeVisible()
  const third = await opened(2)
  expect(third.request).toEqual({
    ...second.request,
    request_id: expect.stringMatching(v7),
    message: 'Другой вопрос',
  })
  expect(third.request.request_id).not.toBe(second.request.request_id)
})

it('formats streamed and final answers as Markdown, but not questions or reasoning', async () => {
  mount()
  fireEvent.click(await launch())
  const first = await opened(0)
  first.socket.frame({ type: 'completed', text: 'Первый ответ', revision: 1 })
  await screen.findByText('Первый ответ')

  const question = '**Мой вопрос**'
  ask(question)
  const { socket } = await opened(1)
  socket.frame({ type: 'thinking', text: '*Размышление*' })
  socket.frame({ type: 'delta', text: '## Черновик\n\n**Пока' })
  socket.frame({ type: 'delta', text: ' предварительно**' })
  expect(screen.getByRole('heading', { name: 'Черновик' })).toBeVisible()
  expect(
    document.querySelector('.result-chat__answer strong'),
  ).toHaveTextContent('Пока предварительно')
  expect(screen.getByText(question)).toBeVisible()
  expect(screen.getByText('*Размышление*')).not.toBeVisible()

  socket.frame({
    type: 'completed',
    text: '## Итог\n\n1. Сохраните `номер`\n2. *Обсудите* результат',
    revision: 2,
  })
  const history = within(screen.getByRole('log'))
  expect(await history.findByRole('heading', { name: 'Итог' })).toBeVisible()
  expect(history.getAllByRole('listitem')).toHaveLength(2)
  expect(history.getByText('номер').tagName).toBe('CODE')
  expect(history.getByText('Обсудите').tagName).toBe('EM')
  expect(history.getByText(question)).toBeVisible()
  expect(history.getByText('*Размышление*')).not.toBeVisible()
  expect(screen.queryByRole('heading', { name: 'Черновик' })).toBeNull()
})

it('renders horizontal rules in a streaming preview', async () => {
  mount()
  fireEvent.click(await launch())
  const { socket } = await opened(0)
  socket.frame({ type: 'delta', text: 'Начало\n\n---\n\nКонец' })
  expect(
    screen.getByText('Конец').closest('.result-chat__answer'),
  ).toContainElement(screen.getByRole('separator'))
})

it('keeps raw HTML and external resources inert in previews and history', async () => {
  mount()
  fireEvent.click(await launch())
  const { socket } = await opened(0)
  const text = [
    '**Ответ**',
    '![Рисунок](https://example.invalid/chart.png) и [источник](https://example.invalid/article)',
    '<img src="https://example.invalid/photo.png">',
    '<iframe src="https://example.invalid/"></iframe>',
    '<button>HTML</button>',
    '[Вложение](data:text/plain,example)',
  ].join('\n\n')
  const panel = screen.getByRole('region', { name: 'Пояснение к результату' })
  function expectInertResources() {
    expect(panel).toHaveTextContent('Рисунок и источник')
    expect(panel.querySelector('img, iframe, [href], [src]')).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'HTML' })).toBeNull()
  }
  socket.frame({ type: 'delta', text })
  expect(screen.getByText('Ответ').closest('strong')).not.toBeNull()
  expectInertResources()
  socket.frame({ type: 'completed', text, revision: 1 })
  expect(
    await within(screen.getByRole('log')).findByText('Ответ'),
  ).toBeVisible()
  expectInertResources()
})

it('retains only the canonical answer for a completed safety refusal', async () => {
  mount()
  fireEvent.click(await launch())
  const { socket } = await opened(0)
  socket.frame({ type: 'thinking', text: 'Черновое размышление' })
  socket.frame({ type: 'delta', text: 'Предварительный текст' })
  socket.frame({
    type: 'completed',
    text: 'Безопасная отбивка',
    revision: 1,
    safety_refusal: true,
  })
  expect(await screen.findByText('Безопасная отбивка')).toBeVisible()
  expect(screen.queryByText('Черновое размышление')).not.toBeInTheDocument()
  expect(screen.queryByText('Предварительный текст')).not.toBeInTheDocument()
  expect(screen.queryByText('Ход рассуждений')).not.toBeInTheDocument()
})

it.each(['error', 'close'])(
  'retries a failed turn (%s) without duplicating the question or changing its request',
  async (failure) => {
    mount()
    fireEvent.click(await launch())
    const first = await opened(0)
    first.socket.frame({ type: 'thinking', text: 'Прерванный анализ' })
    if (failure === 'error')
      first.socket.frame({ type: 'error', text: 'Сервис временно недоступен' })
    else
      act(() => {
        first.socket.dispatchEvent(new CloseEvent('close'))
      })
    expect(await screen.findByRole('alert')).toHaveTextContent(
      failure === 'error' ? 'Сервис временно недоступен' : /соединение/i,
    )
    expect(screen.queryByText('Прерванный анализ')).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox', { name: 'Ваш вопрос' }), {
      target: { value: 'Следующее уточнение' },
    })
    expect(screen.getByRole('button', { name: 'Отправить' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    const second = await opened(1)
    expect(second.request).toEqual(first.request)
    first.socket.frame({
      type: 'completed',
      text: 'Запоздалый ответ',
      revision: 42,
    })
    second.socket.frame({
      type: 'completed',
      text: 'Ответ после повтора',
      revision: 1,
    })
    expect(await screen.findByText('Ответ после повтора')).toBeVisible()
    expect(screen.queryByText('Запоздалый ответ')).not.toBeInTheDocument()
    expect(screen.getAllByText(first.request.message)).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Отправить' })).toBeEnabled()
  },
)

it('guides guests to sign-in and never opens a socket', async () => {
  mount('guest')
  expect(await screen.findByRole('link', { name: /войти/i })).toHaveAttribute(
    'href',
    '/cabinet',
  )
  expect(
    screen.queryByRole('button', { name: 'Получить пояснение' }),
  ).not.toBeInTheDocument()
  expect(Socket.all).toHaveLength(0)
})

it('closes an active socket and discards the previous chat on session invalidation', async () => {
  const { user } = mount()
  fireEvent.click(await launch())
  const { socket } = await opened(0)
  socket.frame({ type: 'delta', text: 'Личные данные' })
  user.kind = 'guest'
  act(() => notifySessionChange())
  expect(await screen.findByRole('link', { name: /войти/i })).toBeVisible()
  expect(socket.close).toHaveBeenCalled()
  socket.frame({ type: 'completed', text: 'Старый ответ', revision: 1 })
  expect(screen.queryByText('Старый ответ')).not.toBeInTheDocument()
  expect(screen.queryByText('Личные данные')).not.toBeInTheDocument()
})

it('refuses to send a stale turn when preflight discovers a different session', async () => {
  const { user } = mount()
  const button = await launch()
  user.session_id = 'session-b'
  fireEvent.click(button)
  expect(await launch()).toBeVisible()
  expect(Socket.all).toHaveLength(0)
})

it('starts a fresh conversation when navigating to another version of the result', async () => {
  const { router } = mount()
  fireEvent.click(await launch())
  const first = await opened(0)
  first.socket.frame({ type: 'delta', text: 'Ответ о старой версии' })
  await act(() => router.navigate(nextVersionPath))
  const button = await launch()
  expect(first.socket.close).toHaveBeenCalled()
  expect(screen.queryByText('Ответ о старой версии')).not.toBeInTheDocument()
  expect(Socket.all).toHaveLength(1)
  fireEvent.click(button)
  const second = await opened(1)
  expect(second.socket.url).toContain(nextVersionPath + '/explanation/chat')
  expect(second.request.conversation_id).not.toBe(first.request.conversation_id)
  expect(second.request.expected_revision).toBe(0)
})

it('closes the socket on unmount and ignores a late open or message', async () => {
  const { unmount } = mount()
  fireEvent.click(await launch())
  await waitFor(() => expect(Socket.all).toHaveLength(1))
  const socket = Socket.all[0]
  unmount()
  expect(socket.close).toHaveBeenCalled()
  socket.dispatchEvent(new Event('open'))
  socket.frame({ type: 'completed', text: 'Старый ответ', revision: 1 })
  expect(socket.send).not.toHaveBeenCalled()
})
