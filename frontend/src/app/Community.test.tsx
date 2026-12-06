import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { t } from '@shared/i18n'

afterEach(() => vi.unstubAllGlobals())
function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}

it.each(['member', 'guest'])(
  'shows ownership only for the signed-in author (%s)',
  async (kind) => {
    const topic = {
      topic_id: 'topic-id',
      title: 'Тема участника',
      body: 'Текст темы',
      author_alias: 'Участник 123',
      created_at: '2026-01-01T00:00:00Z',
      is_own: true,
    }
    vi.stubGlobal('fetch', async (path: string) => {
      if (path.endsWith('/auth/session'))
        return Response.json({
          kind,
          roles: kind === 'member' ? ['patient'] : [],
          session_id: 's',
        })
      if (path.endsWith('/community/topics/topic-id'))
        return Response.json(topic)
      if (path.includes('/posts?'))
        return Response.json({
          items: [
            { ...topic, title: undefined, post_id: 'own', body: 'Свой ответ' },
            {
              ...topic,
              title: undefined,
              post_id: 'other',
              body: 'Чужой ответ',
              is_own: false,
            },
          ],
          total: 2,
          limit: 20,
        })
      return Response.json({})
    })
    open('/community/topic-id')
    await screen.findByText('Свой ответ')
    if (kind === 'member') {
      await waitFor(() =>
        expect(screen.getAllByText('Вы', { exact: true })).toHaveLength(2),
      )
      const ownArticle = screen.getByText('Свой ответ').closest('article')!
      expect(within(ownArticle).getByText('Вы', { exact: true })).toBeVisible()
      const topicArticle = screen
        .getByRole('heading', { name: topic.title })
        .closest('article')!
      expect(
        within(topicArticle).getByText('Вы', { exact: true }),
      ).toBeVisible()
    } else {
      expect(screen.queryByText('Вы', { exact: true })).toBeNull()
    }
    const otherArticle = screen.getByText('Чужой ответ').closest('article')!
    expect(within(otherArticle).queryByText('Вы', { exact: true })).toBeNull()
  },
)

it.each(['patient', 'editor'])(
  'does not request the moderation queue as %s',
  async (role) => {
    const paths: string[] = []
    vi.stubGlobal('fetch', async (path: string) => {
      paths.push(path)
      return Response.json({
        kind: role === 'patient' ? 'member' : 'staff',
        roles: [role],
        session_id: 's',
      })
    })
    open('/moderation')
    expect(await screen.findByText(t('community.adminOnly'))).toBeVisible()
    expect(paths).not.toContain('/api/v1/moderation/cases?offset=0')
  },
)
it.each(['', 'Test reason'])(
  'submits a decision with reason "%s" bound to the case version and session',
  async (reason) => {
    let decision: RequestInit | undefined
    vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
      if (path.endsWith('/auth/session'))
        return Response.json({
          kind: 'staff',
          roles: ['admin'],
          session_id: 'my-session',
        })
      if (path.includes('/moderation/cases?'))
        return Response.json({
          items: decision
            ? []
            : [
                {
                  case_id: 'c1',
                  version: 1,
                  body: 'Pending text',
                  kind: 'submission',
                  author_id: 'author',
                },
              ],
          limit: 20,
          total: decision ? 0 : 1,
          offset: 0,
        })
      if (path.endsWith('/cases/c1/decision')) {
        decision = init
        return Response.json(
          { operation_id: 'op', status_url: '/api/v1/operations/community/op' },
          { status: 202 },
        )
      }
      if (path.endsWith('/operations/community/op'))
        return Response.json({
          operation_id: 'op',
          state: 'succeeded',
          resources: [],
        })
      throw new Error('Unexpected request')
    })
    open('/moderation')
    expect(await screen.findByText('Pending text')).toBeVisible()
    expect(
      screen.queryByRole('option', { name: t('community.hide') }),
    ).not.toBeInTheDocument()
    const decisionForm = within(
      screen.getByRole('group', { name: t('community.decision') }),
    )
    fireEvent.change(decisionForm.getByLabelText(t('community.action')), {
      target: { value: 'reject' },
    })
    const reasonField = decisionForm.getByLabelText(
      t('community.optionalReason'),
    )
    expect(reasonField).not.toBeRequired()
    fireEvent.change(reasonField, {
      target: { value: reason },
    })
    fireEvent.click(
      decisionForm.getByRole('button', { name: t('community.send') }),
    )
    expect(await screen.findByText(t('community.empty'))).toBeVisible()
    expect(decision?.method).toBe('PUT')
    expect(new Headers(decision?.headers).get('X-Portal-Session')).toBe(
      'my-session',
    )
    expect(JSON.parse(String(decision?.body))).toEqual({
      action: 'reject',
      reason,
      expected_version: 1,
    })
  },
)

const topic = {
  topic_id: 'topic',
  title: 'Открытая тема',
  body: 'Текст темы',
  author_alias: 'Участник',
  created_at: '2026-01-01T00:00:00Z',
}
const reply = {
  ...topic,
  title: undefined,
  post_id: 'reply',
  body: 'Новый ответ',
}
const topicApi = '/api/v1/community/topics/topic'
const operationUrl = '/api/v1/operations/community/test-op'
const page = (items: unknown[]) =>
  Response.json({ items, limit: 20, total: items.length, offset: 0 })
const accepted = () =>
  Response.json(
    { operation_id: 'test-op', status_url: operationUrl },
    { status: 202 },
  )
const operation = (error?: { code: string }) =>
  Response.json({
    operation_id: 'test-op',
    state: error ? 'rejected' : 'succeeded',
    resources: [],
    error,
  })
const session = (role: 'patient' | 'admin', active = false) =>
  Response.json({
    kind: role === 'patient' ? 'member' : 'staff',
    roles: [role],
    session_id: 'my-session',
    publication_restriction: {
      active,
      reason: active ? 'Нарушение правил' : null,
      since: active ? '2026-01-01T00:00:00Z' : null,
    },
  })

async function submitReply() {
  const publish = await screen.findByRole('button', {
    name: t('community.publishReply'),
  })
  fireEvent.change(screen.getByLabelText(t('community.body')), {
    target: { value: reply.body },
  })
  fireEvent.click(publish)
}

it('waits for the operation and reloads the list when a reply is published', async () => {
  let published = false
  let write: RequestInit | undefined
  let release!: (response: Response) => void
  const receiptResult = new Promise<Response>((resolve) => {
    release = resolve
  })
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    if (path.endsWith('/auth/session')) return session('patient')
    if (path === topicApi) return Response.json(topic)
    if (path === topicApi + '/posts?offset=0')
      return page(published ? [reply] : [])
    if (path === topicApi + '/posts' && init.method === 'POST') {
      write = init
      return accepted()
    }
    if (path === operationUrl) return receiptResult
    throw new Error('Unexpected ' + path)
  })
  open('/community/topic')
  await submitReply()
  await screen.findByText(t('api.pending'))
  expect(
    screen.queryByText(t('community.replyPublished')),
  ).not.toBeInTheDocument()
  published = true
  release(operation())
  expect(await screen.findByText(t('community.replyPublished'))).toBeVisible()
  expect(await screen.findByText(reply.body)).toBeVisible()
  expect(screen.getByLabelText(t('community.body'))).toHaveValue('')
  expect(JSON.parse(String(write?.body))).toEqual({ body: reply.body })
})

it.each(['http', 'operation'])(
  'shows the ban after a %s rejection and restores publishing on focus after unban',
  async (rejection) => {
    let active = false
    const banned = { code: 'PUBLICATION_BANNED' }
    vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
      if (path.endsWith('/auth/session')) return session('patient', active)
      if (path === topicApi) return Response.json(topic)
      if (path === topicApi + '/posts?offset=0') return page([reply])
      if (path === topicApi + '/posts' && init.method === 'POST') {
        active = true
        return rejection === 'http'
          ? Response.json(banned, { status: 403 })
          : accepted()
      }
      if (path === operationUrl) return operation(banned)
      throw new Error('Unexpected ' + path)
    })
    open('/community/topic')
    await submitReply()
    expect(await screen.findByText(/Нарушение правил/)).toBeVisible()
    expect(
      screen.queryByRole('button', { name: t('community.publishReply') }),
    ).not.toBeInTheDocument()
    expect(await screen.findByText(reply.body)).toBeVisible()
    const menu = screen.getByRole('button', { name: 'Действия с ответом' })
    fireEvent.click(menu)
    expect(
      screen.getByRole('button', { name: t('community.flag') }),
    ).toBeVisible()
    expect(
      screen.queryByText(t('community.deletePost')),
    ).not.toBeInTheDocument()
    fireEvent.keyDown(
      screen.getByRole('button', { name: t('community.flag') }),
      { key: 'Escape' },
    )
    expect(menu).toHaveAttribute('aria-expanded', 'false')
    expect(menu).toHaveFocus()
    active = false
    fireEvent.focus(window)
    expect(
      await screen.findByRole('button', { name: t('community.publishReply') }),
    ).toBeEnabled()
    expect(screen.queryByText(/Нарушение правил/)).not.toBeInTheDocument()
  },
)

it.each(['topic', 'reply'])(
  'lets an administrator delete a %s directly and refreshes the discussion',
  async (target) => {
    const deletingTopic = target === 'topic'
    const deletePath = deletingTopic ? topicApi : topicApi + '/posts/reply'
    let deleted = false
    let write: RequestInit | undefined
    vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
      if (path.endsWith('/auth/session')) return session('admin')
      if (path === deletePath && init.method === 'DELETE') {
        write = init
        return accepted()
      }
      if (path === operationUrl) {
        deleted = true
        return operation()
      }
      if (path === topicApi) return Response.json(topic)
      if (path === topicApi + '/posts?offset=0')
        return page(deleted ? [] : [reply])
      if (path === '/api/v1/community/topics?offset=0') return page([])
      throw new Error('Unexpected ' + path)
    })
    open('/community/topic')
    const label = t(
      deletingTopic ? 'community.deleteTopic' : 'community.deletePost',
    )
    fireEvent.click(
      await screen.findByRole('button', {
        name: deletingTopic ? 'Действия с темой' : 'Действия с ответом',
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: label }))
    const dialog = within(screen.getByRole('dialog', { name: label }))
    const form = within(dialog.getByRole('group', { name: label }))
    const reason = form.getByLabelText(t('community.reason'))
    expect(reason).toBeRequired()
    fireEvent.change(reason, {
      target: { value: ' Спам ' },
    })
    fireEvent.click(
      form.getByRole('button', { name: t('community.confirmDelete') }),
    )
    await waitFor(() => {
      expect(
        screen.queryByText(deletingTopic ? topic.body : reply.body),
      ).not.toBeInTheDocument()
    })
    if (deletingTopic) {
      expect(
        await screen.findByRole('heading', { name: t('community.topics') }),
      ).toBeVisible()
    } else {
      expect(screen.getByText(topic.body)).toBeVisible()
    }
    expect(JSON.parse(String(write?.body))).toEqual({ reason: 'Спам' })
    const headers = new Headers(write?.headers)
    expect(headers.get('X-Portal-Session')).toBe('my-session')
    expect(headers.get('Idempotency-Key')).toBeTruthy()
  },
)

it('offers no report action on your own reply', async () => {
  const reply = {
    topic_id: 'topic-id',
    body: 'Свой ответ',
    author_alias: 'Участник 123',
    created_at: '2026-01-01T00:00:00Z',
  }
  vi.stubGlobal('fetch', async (path: string) => {
    if (path.endsWith('/auth/session'))
      return Response.json({
        kind: 'member',
        roles: ['patient'],
        session_id: 's',
      })
    if (path.endsWith('/community/topics/topic-id'))
      return Response.json({ ...reply, title: 'Тема', body: 'Текст темы' })
    if (path.includes('/posts?'))
      return Response.json({
        items: [
          { ...reply, post_id: 'own', is_own: true },
          { ...reply, post_id: 'other', body: 'Чужой ответ' },
        ],
        total: 2,
        limit: 20,
      })
    return Response.json({})
  })
  open('/community/topic-id')
  const own = (await screen.findByText('Свой ответ')).closest('article')!
  expect(
    within(own).queryByRole('button', { name: 'Действия с ответом' }),
  ).not.toBeInTheDocument()
  const other = screen.getByText('Чужой ответ').closest('article')!
  fireEvent.click(
    within(other).getByRole('button', { name: 'Действия с ответом' }),
  )
  expect(
    screen.getByRole('button', { name: t('community.flag') }),
  ).toBeVisible()
})

it('shows ban controls in the queue only for non-admin authors and shares the result', async () => {
  const updates: unknown[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path.endsWith('/auth/session'))
      return Response.json({ kind: 'staff', roles: ['admin'], session_id: 's' })
    if (path.includes('/admin/accounts?'))
      return Response.json({
        items: [{ id: 'admin-author', role: 'admin' }],
        total: 1,
        limit: 20,
        offset: 0,
      })
    if (path.includes('/moderation/cases?'))
      return Response.json({
        items: [
          {
            case_id: 'c1',
            version: 1,
            body: 'Первый',
            kind: 'complaint',
            author_id: 'author',
          },
          {
            case_id: 'c2',
            version: 1,
            body: 'Второй',
            kind: 'complaint',
            author_id: 'author',
          },
          {
            case_id: 'c3',
            version: 1,
            body: 'От админа',
            kind: 'complaint',
            author_id: 'admin-author',
          },
        ],
        total: 3,
        limit: 20,
        offset: 0,
      })
    if (path.endsWith('/admin/accounts/author/publication-restriction')) {
      updates.push(JSON.parse(String(init?.body)))
      return Response.json({
        active: true,
        reason: 'Спам',
        since: '2026-01-01T00:00:00Z',
      })
    }
    throw new Error('Unexpected request ' + path)
  })
  open('/moderation')
  const card = async (text: string) =>
    within((await screen.findByText(text)).closest('li')!)
  const adminCard = await card('От админа')
  await waitFor(() =>
    expect(adminCard.getByText('Администратор')).toBeVisible(),
  )
  expect(
    adminCard.queryByRole('button', { name: 'Запретить публикации' }),
  ).not.toBeInTheDocument()
  const first = await card('Первый')
  // The current state is unknown here, so both actions are available.
  expect(
    first.getByRole('button', { name: 'Снять запрет публикаций' }),
  ).toBeVisible()
  fireEvent.click(first.getByRole('button', { name: 'Запретить публикации' }))
  const dialog = within(
    screen.getByRole('dialog', { name: 'Запретить публикации' }),
  )
  fireEvent.change(dialog.getByLabelText(t('community.reason')), {
    target: { value: 'Спам' },
  })
  fireEvent.click(dialog.getByRole('button', { name: 'Подтвердить' }))
  const second = await card('Второй')
  expect(
    await second.findByText('Публикации запрещены. Причина: Спам'),
  ).toBeVisible()
  expect(
    second.getByRole('button', { name: 'Снять запрет публикаций' }),
  ).toBeVisible()
  expect(updates).toEqual([{ active: true, reason: 'Спам' }])
})
