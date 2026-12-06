import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import App from './App'
import { validateAdminPath } from '@shared/adminPath'

afterEach(() => {
  document.querySelector('meta[name=portal-admin-path]')?.remove()
  vi.unstubAllGlobals()
})
function open(path: string, role: string, custom?: string) {
  if (custom) {
    const meta = document.createElement('meta')
    meta.name = 'portal-admin-path'
    meta.content = custom
    document.head.append(meta)
  }
  const calls: string[] = []
  vi.stubGlobal('fetch', async (url: string) => {
    calls.push(url)
    return Response.json(
      url.endsWith('/auth/session')
        ? {
            kind: role === 'patient' ? 'member' : 'staff',
            roles: [role],
            session_id: 's',
          }
        : { items: [], total: 0 },
    )
  })
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
  return calls
}
it.each([
  ['/admin', undefined],
  ['/staff/console', '/staff/console'],
])('mounts administrator tools at %s', async (path, custom) => {
  open(path!, 'admin', custom)
  expect(
    await screen.findByRole('heading', { name: 'Администрирование' }),
  ).toBeInTheDocument()
  fireEvent.click(
    within(
      screen.getByRole('navigation', { name: 'Разделы администрирования' }),
    ).getByRole('link', { name: 'Анкета' }),
  )
  expect(
    await screen.findByRole('heading', { name: 'Публикация анкеты' }),
  ).toBeInTheDocument()
})
it('loads AI settings from the admin panel and treats the API key as write-only', async () => {
  const settings = {
    enabled: false,
    hostname: 'https://ai.example',
    model: 'first',
    timeout_seconds: 30.5,
    max_output_tokens: 256,
    max_history_pairs: 4,
    max_context_chars: 4096,
  }
  let current = { ...settings, has_api_key: false }
  const writes: object[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/auth/session'))
      return Response.json({ kind: 'staff', roles: ['admin'], session_id: 's' })
    if (url !== '/api/v1/admin/ai-settings')
      return Response.json({ items: [], total: 0 })
    expect(new Headers(init.headers).get('X-Portal-Session')).toBe('s')
    if (init.method === 'PUT') {
      expect(new Headers(init.headers).get('X-Portal-Request')).toBe('1')
      const { api_key, ...fields } = JSON.parse(String(init.body))
      writes.push(JSON.parse(String(init.body)))
      current = {
        ...fields,
        has_api_key: Boolean(api_key) || current.has_api_key,
      }
    }
    return Response.json(current)
  })
  render(
    <MemoryRouter initialEntries={['/admin']}>
      <App />
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByRole('link', { name: 'Настройки ИИ' }))
  const key = () => screen.getByLabelText('Новый API-ключ')
  expect(await screen.findByDisplayValue('first')).toBeVisible()
  expect(key()).toHaveAttribute('type', 'password')
  fireEvent.click(screen.getByLabelText('Включить ИИ'))
  fireEvent.change(key(), { target: { value: 'test-secret' } })
  const save = () =>
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить настройки' }))
  save()
  expect(await screen.findByText('API-ключ настроен.')).toBeVisible()
  expect(key()).toHaveValue('')
  expect(screen.queryByDisplayValue('test-secret')).toBeNull()
  fireEvent.change(screen.getByLabelText('Модель'), {
    target: { value: 'second' },
  })
  fireEvent.change(key(), { target: { value: '   ' } })
  save()
  await screen.findByText('Настройки сохранены.')
  expect(await screen.findByDisplayValue('second')).toBeVisible()
  fireEvent.change(await screen.findByLabelText('URL провайдера'), {
    target: { value: 'https://another.example' },
  })
  expect(key()).toBeRequired()
  expect(key()).toHaveAccessibleDescription(
    /При смене URL провайдера введите новый ключ/,
  )
  save()
  expect(key()).toBeInvalid()
  expect(writes).toEqual([
    { ...settings, enabled: true, api_key: 'test-secret' },
    { ...settings, enabled: true, model: 'second' },
  ])
})
it('does not leave an alias at /admin when the route changes', async () => {
  const calls = open('/admin', 'admin', '/staff/console')
  expect(
    screen.queryByRole('heading', { name: 'Администрирование' }),
  ).toBeNull()
  expect(calls).not.toContain('/api/v1/auth/session')
})

it('keeps the administrator workspace mounted when moving from the cabinet to a section', async () => {
  open('/cabinet', 'admin')
  const heading = await screen.findByRole('heading', {
    name: 'Администрирование',
  })
  const sections = screen.getByRole('navigation', {
    name: 'Разделы администрирования',
  })
  const users = within(sections).getByRole('link', {
    name: 'Пользователи и роли',
  })
  fireEvent.click(users)
  expect(screen.getByRole('heading', { name: 'Администрирование' })).toBe(
    heading,
  )
  expect(users).toHaveAttribute('aria-current', 'page')
  expect(
    await screen.findByRole('heading', { name: 'Пользователи' }),
  ).toBeVisible()
  fireEvent.click(
    within(sections).getByRole('link', { name: 'Модерация сообщества' }),
  )
  expect(
    screen.getByRole('navigation', { name: 'Разделы администрирования' }),
  ).toBe(sections)
})
it.each([
  '/',
  '/api/v1/admin',
  '/cabinet/staff',
  'https://admin.example',
  '/staff/:user',
  '/staff//admin',
  '/staff/',
  '/' + 'a'.repeat(200),
])('rejects conflicting or invalid paths: %s', (path) => {
  expect(() => validateAdminPath(path)).toThrow('PORTAL_ADMIN_PATH')
})
it.each(['patient', 'editor'])(
  'does not request admin data for %s',
  async (role) => {
    const calls = open('/admin?section=ai', role)
    expect(
      await screen.findByText('Доступ только для администратора.'),
    ).toBeInTheDocument()
    expect(calls.filter((p) => p !== '/api/v1/auth/session')).toEqual([])
  },
)

it('updates publication access from the account card and retries with the same key', async () => {
  const updates: { active: boolean; reason: string; key: string | null }[] = []
  let restriction: {
    active: boolean
    reason: string | null
    since: string | null
  } = {
    active: false,
    reason: null,
    since: null,
  }
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/auth/session'))
      return Response.json({ kind: 'staff', roles: ['admin'], session_id: 's' })
    if (url.startsWith('/api/v1/admin/accounts?'))
      return Response.json({
        items: [
          {
            id: 'editor-id',
            role: 'editor',
            publication_restriction: restriction,
          },
          { id: 'admin-id', role: 'admin' },
        ],
        total: 2,
      })
    if (url === '/api/v1/admin/accounts/editor-id/publication-restriction') {
      expect(init.method).toBe('PUT')
      const headers = new Headers(init.headers)
      expect(headers.get('X-Portal-Session')).toBe('s')
      expect(headers.get('X-Portal-Request')).toBe('1')
      const body = JSON.parse(String(init.body))
      updates.push({ ...body, key: headers.get('Idempotency-Key') })
      if (updates.length === 1) return new Response(null, { status: 503 })
      restriction = {
        active: body.active,
        reason: body.active ? body.reason : null,
        since: body.active ? '2026-01-01T00:00:00Z' : null,
      }
      return Response.json(restriction)
    }
    return Response.json({ items: [], total: 0 })
  })
  render(
    <MemoryRouter initialEntries={['/admin?section=users']}>
      <App />
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'editor-id' }))
  const card = () =>
    within(screen.getByRole('dialog', { name: 'Карточка пользователя' }))
  const closeCard = () =>
    fireEvent.click(card().getByRole('button', { name: 'Закрыть' }))
  fireEvent.click(card().getByRole('button', { name: 'Запретить публикации' }))
  function submit(label: string, reason: string) {
    const dialog = within(screen.getByRole('dialog', { name: label }))
    const form = within(dialog.getByRole('group', { name: label }))
    fireEvent.change(form.getByLabelText('Причина'), {
      target: { value: reason },
    })
    fireEvent.click(form.getByRole('button', { name: 'Подтвердить' }))
  }
  submit('Запретить публикации', ' Спам ')
  fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))
  expect(
    await screen.findByText('Публикации запрещены. Причина: Спам'),
  ).toBeVisible()
  closeCard()
  fireEvent.click(screen.getByRole('button', { name: 'admin-id' }))
  expect(
    card().queryByRole('button', { name: 'Снять запрет публикаций' }),
  ).not.toBeInTheDocument()
  closeCard()
  fireEvent.click(screen.getByRole('button', { name: 'editor-id' }))
  const lift = await card().findByRole('button', {
    name: 'Снять запрет публикаций',
  })
  expect(screen.getByText('Публикации запрещены. Причина: Спам')).toBeVisible()
  fireEvent.click(lift)
  submit('Снять запрет публикаций', 'Жалоба рассмотрена')
  expect(await screen.findByText('Запрет снят.')).toBeVisible()
  expect(updates[0]).toMatchObject({ active: true, reason: 'Спам' })
  expect(updates[0].key).toBeTruthy()
  expect(updates[1]).toEqual(updates[0])
  expect(updates[2]).toMatchObject({
    active: false,
    reason: 'Жалоба рассмотрена',
  })
  expect(updates[2].key).not.toBe(updates[0].key)
})

it('pages through a user’s materials and opens the parent discussion of a hidden reply', async () => {
  const topic = {
    id: 'topic-id',
    kind: 'topic',
    title: 'Открытая тема',
    body: 'Текст темы',
    status: 'published',
  }
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.endsWith('/auth/session'))
      return Response.json({ kind: 'staff', roles: ['admin'], session_id: 's' })
    if (url.startsWith('/api/v1/admin/accounts?'))
      return Response.json({
        items: [{ id: 'reader-id', role: 'patient' }],
        total: 1,
      })
    if (url.startsWith('/api/v1/admin/accounts/reader-id/content?'))
      return Response.json({
        items: url.endsWith('offset=20')
          ? [
              {
                ...topic,
                id: 'reply-id',
                kind: 'comment',
                title: 'Скрытый ответ',
                status: 'hidden',
                topic_id: topic.id,
              },
            ]
          : [
              topic,
              {
                ...topic,
                id: 'pending-id',
                title: 'Тема на модерации',
                status: 'pending',
              },
            ],
        total: 21,
      })
    if (url === '/api/v1/community/topics/topic-id')
      return Response.json({
        topic_id: topic.id,
        title: topic.title,
        body: topic.body,
        author_alias: 'Участник',
        created_at: '2026-01-01T00:00:00Z',
      })
    return Response.json({ items: [], total: 0, limit: 20 })
  })
  render(
    <MemoryRouter initialEntries={['/admin?section=users']}>
      <App />
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByText('reader-id', { selector: 'button' }))
  const dialog = screen.getByRole('dialog', { name: 'Карточка пользователя' })
  const card = within(dialog)
  expect(
    await card.findByRole('link', { name: 'Открытая тема' }),
  ).toHaveAttribute('href', '/community/topic-id')
  expect(card.queryByRole('link', { name: 'Тема на модерации' })).toBeNull()
  const pages = within(
    card.getByRole('navigation', { name: 'Страницы материалов' }),
  )
  const previous = pages.getByRole('button', { name: 'Назад' })
  const next = pages.getByRole('button', { name: 'Далее' })
  expect(previous).toBeDisabled()
  fireEvent.click(next)
  const reply = await card.findByRole('link', { name: 'Скрытый ответ' })
  expect(reply).toHaveAttribute('href', '/community/topic-id')
  expect(previous).toBeEnabled()
  expect(next).toBeDisabled()
  fireEvent.click(reply)
  expect(
    await screen.findByRole('heading', { name: 'Открытая тема' }),
  ).toBeVisible()
  expect(dialog).not.toBeInTheDocument()
})
