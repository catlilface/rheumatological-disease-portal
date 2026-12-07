import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'

const id = '01980000-0000-7000-8000-000000000001'
const session = '01980000-0000-7000-8000-000000000002'
const op = '01980000-0000-7000-8000-000000000003'
const base = '/api/v1/content/materials'
const status = '/api/v1/operations/content/' + op
const body = {
  kind: 'article',
  editorial_code: 'K1',
  source_version: '1.0',
  section: 'diseases',
  disease_tag: '',
  slug: 'review',
  title: 'На проверку',
  summary: 'Описание',
  body_markdown: 'Текст редакции',
  template_version: 'v1',
  sources: [{ title: 'Источник', url: 'https://example.test/guide' }],
}

afterEach(() => vi.unstubAllGlobals())

function cabinet(
  role: string,
  handler: (path: string, init: RequestInit) => Response | Promise<Response>,
  isRestricted = () => false,
  materials = () =>
    Response.json({ items: [], total: 0, limit: 20, offset: 0 }),
) {
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    if (path.startsWith(base + '?')) return materials()
    if (path === '/api/v1/auth/session') {
      const active = isRestricted()
      return Response.json({
        kind: 'staff',
        roles: [role],
        session_id: session,
        publication_restriction: {
          active,
          reason: active ? 'Нарушение правил' : null,
          since: active ? '2026-01-01T00:00:00Z' : null,
        },
      })
    }
    expect(new Headers(init.headers).get('X-Portal-Session')).toBe(session)
    return handler(path, init)
  })
  render(
    <MemoryRouter initialEntries={[role === 'admin' ? '/admin' : '/cabinet']}>
      <App />
    </MemoryRouter>,
  )
}
it('opens a pending revision from the admin queue without typing an ID', async () => {
  cabinet('admin', (path) => {
    if (path === '/api/v1/content/review-queue?limit=20&offset=0')
      return Response.json({
        items: [{ material_id: id, title: body.title, status: 'under_review' }],
        total: 1,
        limit: 20,
        offset: 0,
      })
    if (path === base + '/' + id)
      return Response.json({
        material_id: id,
        version: 2,
        status: 'under_review',
        content: body,
      })
    throw new Error('Unexpected ' + path)
  })
  const pending = await screen.findByText(body.title, { selector: 'button' })
  expect(pending).toHaveAccessibleName(body.title)
  fireEvent.click(pending)
  expect(await screen.findByRole('button', { name: 'Одобрить' })).toBeEnabled()
  expect(screen.getByLabelText('ID материала')).toHaveValue('')
})

it('requires a rejection reason and waits for the Content outcome before showing rejection', async () => {
  let rejected = false
  let release!: () => void
  const writes: unknown[] = []
  cabinet('admin', async (path, init) => {
    if (path === base + '/' + id)
      return Response.json({
        material_id: id,
        version: rejected ? 3 : 2,
        status: rejected ? 'rejected' : 'under_review',
        rejection_reason: rejected ? 'Уточните источники.' : '',
        content: body,
      })
    if (path === base + '/' + id + '/rejections') {
      writes.push(JSON.parse(String(init.body)))
      return Response.json(
        { operation_id: op, status_url: status },
        { status: 202 },
      )
    }
    if (path === status) {
      await new Promise<void>((resolve) => {
        release = resolve
      })
      rejected = true
      return Response.json({
        operation_id: op,
        state: 'succeeded',
        resources: [
          { resource_type: 'knowledge_article', resource_id: id, version: 3 },
        ],
      })
    }
    if (path.includes('/review-queue'))
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    throw new Error('Unexpected ' + path)
  })
  await openMaterial()
  const button = await screen.findByRole('button', {
    name: 'Отклонить материал',
  })
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Причина отклонения'), {
    target: { value: 'Уточните источники.' },
  })
  fireEvent.click(button)
  await waitFor(() => expect(release).toBeTypeOf('function'))
  expect(screen.queryByText('Отклонён', { selector: 'span' })).toBeNull()
  await act(async () => release())
  expect(
    await screen.findByText('Уточните источники.', { exact: false }),
  ).toBeVisible()
  expect(writes).toEqual([
    { expected_version: 2, reason: 'Уточните источники.' },
  ])
  expect(screen.queryByRole('button', { name: 'Одобрить' })).toBeNull()
})

it('lets the editor correct a rejected revision before submitting it again', async () => {
  let version = 3
  let nextVersion = 3
  const writes: { path: string; body: Record<string, unknown> }[] = []
  cabinet('editor', (path, init) => {
    if (path === base + '/' + id && init.method === 'PUT') {
      writes.push({ path, body: JSON.parse(String(init.body)) })
      nextVersion = 4
      return Response.json(
        { operation_id: op, status_url: status },
        { status: 202 },
      )
    }
    if (path === base + '/' + id + '/submissions') {
      writes.push({ path, body: JSON.parse(String(init.body)) })
      nextVersion = 5
      return Response.json(
        { operation_id: op, status_url: status },
        { status: 202 },
      )
    }
    if (path === base + '/' + id)
      return Response.json({
        material_id: id,
        version,
        status:
          version === 3 ? 'rejected' : version === 4 ? 'draft' : 'under_review',
        rejection_reason: version === 3 ? 'Уточните источники.' : '',
        content: {
          ...body,
          body_markdown:
            version === 3 ? body.body_markdown : 'Исправленный текст.',
        },
      })
    if (path === status) {
      version = nextVersion
      return Response.json({
        operation_id: op,
        state: 'succeeded',
        resources: [
          { resource_type: 'knowledge_article', resource_id: id, version },
        ],
      })
    }
    throw new Error('Unexpected ' + path)
  })
  await openMaterial()
  expect(
    await screen.findByText('Уточните источники.', { exact: false }),
  ).toBeVisible()
  expect(screen.queryByRole('button', { name: 'На рецензирование' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Текст (Markdown)'), {
    target: { value: 'Исправленный текст.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить черновик' }))
  const submit = await screen.findByRole('button', {
    name: 'На рецензирование',
  })
  expect(screen.queryByText('Уточните источники.', { exact: false })).toBeNull()
  fireEvent.click(submit)
  expect(
    await screen.findByText('На проверке', { selector: 'span' }),
  ).toBeVisible()
  expect(writes.map((write) => write.body.expected_version)).toEqual([3, 4])
  expect((writes[0].body.content as typeof body).body_markdown).toBe(
    'Исправленный текст.',
  )
})

it('reloads a selected material when reopening it after an external moderation decision', async () => {
  let rejected = false
  cabinet(
    'editor',
    (path) => {
      if (path === base + '/' + id)
        return Response.json({
          material_id: id,
          version: rejected ? 3 : 2,
          status: rejected ? 'rejected' : 'under_review',
          rejection_reason: rejected ? 'Новая причина отклонения.' : '',
          content: body,
        })
      throw new Error('Unexpected ' + path)
    },
    () => false,
    () =>
      Response.json({
        items: [
          {
            id,
            kind: 'article',
            title: body.title,
            body: body.summary,
            status: rejected ? 'rejected' : 'under_review',
            version: rejected ? 3 : 2,
            updated_at: '2026-12-07T10:00:00Z',
            rejection_reason: rejected ? 'Новая причина отклонения.' : '',
          },
        ],
        total: 1,
        limit: 20,
        offset: 0,
      }),
  )
  fireEvent.click(await screen.findByRole('button', { name: body.title }))
  await screen.findByText(/Версия 2 · На проверке/)
  rejected = true
  fireEvent.click(
    screen.getByRole('button', { name: 'Обновить мои материалы' }),
  )
  await within(screen.getByRole('list')).findByText('Новая причина отклонения.')
  fireEvent.click(screen.getByRole('button', { name: body.title }))
  expect(await screen.findByText(/Версия 3 · Отклонён/)).toBeVisible()
})

it('keeps the empty queue visible while refreshing', async () => {
  const response = { items: [], total: 0, limit: 20, offset: 0 }
  const path = '/api/v1/content/review-queue?limit=20&offset=0'
  let release: (() => void) | undefined
  const delayed = new Promise<void>((resolve) => {
    release = resolve
  })
  let calls = 0
  cabinet('admin', (url) => {
    if (url !== path) throw new Error('Unexpected ' + url)
    if (++calls === 1) return Response.json(response)
    return delayed.then(() => Response.json(response))
  })
  const empty = await screen.findByText(
    'Материалов на проверке или к публикации пока нет.',
  )
  const refresh = screen.getByRole('button', { name: 'Обновить список' })
  fireEvent.click(refresh)
  expect(refresh).toHaveAttribute('aria-busy', 'true')
  expect(empty).toBeVisible()
  release?.()
  await waitFor(() => expect(refresh).toHaveAttribute('aria-busy', 'false'))
  expect(empty).toBeInTheDocument()
})

async function openMaterial() {
  fireEvent.change(await screen.findByLabelText('ID материала'), {
    target: { value: id },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Открыть материал' }))
}

it('warns a banned editor and keeps existing drafts readable', async () => {
  let restricted = true
  cabinet(
    'editor',
    (path) => {
      if (path === base + '/' + id)
        return Response.json({
          material_id: id,
          version: 1,
          status: 'draft',
          content: body,
        })
      throw new Error('Unexpected ' + path)
    },
    () => restricted,
  )
  expect(await screen.findByText(/Нарушение правил/)).toBeVisible()
  expect(
    screen.queryByRole('form', { name: 'Текст материала' }),
  ).not.toBeInTheDocument()
  await openMaterial()
  expect(await screen.findByText(body.body_markdown)).toBeVisible()
  expect(
    screen.queryByRole('button', { name: 'На рецензирование' }),
  ).not.toBeInTheDocument()
  expect(
    screen.queryByRole('link', { name: 'Новая статья' }),
  ).not.toBeInTheDocument()
  restricted = false
  fireEvent.focus(window)
  expect(
    await screen.findByRole('button', { name: 'На рецензирование' }),
  ).toBeEnabled()
  expect(screen.getByLabelText('Текст (Markdown)')).toHaveValue(
    body.body_markdown,
  )
})

it.each([
  {
    content: { ...body, kind: 'doctor_route', section: '', sources: [] },
    resourceType: 'doctor_route',
  },
  { content: body, resourceType: 'knowledge_article' },
])(
  'creates $resourceType and opens the material returned by Content',
  async ({ content, resourceType }) => {
    const writes: unknown[] = []
    cabinet('editor', (path, init) => {
      if (path === base && init.method === 'POST') {
        writes.push(JSON.parse(String(init.body)))
        return Response.json(
          { operation_id: op, status_url: status },
          { status: 202 },
        )
      }
      if (path === status)
        return Response.json({
          operation_id: op,
          state: 'succeeded',
          resources: [
            { resource_type: resourceType, resource_id: id, version: 1 },
          ],
        })
      if (path === base + '/' + id)
        return Response.json({
          material_id: id,
          version: 1,
          status: 'draft',
          content,
        })
      throw new Error('Unexpected ' + path)
    })
    expect(
      screen.queryByRole('form', { name: 'Текст материала' }),
    ).not.toBeInTheDocument()
    fireEvent.click(await screen.findByRole('link', { name: 'Новая статья' }))
    expect(
      await screen.findByRole('heading', { name: 'Новая статья' }),
    ).toBeVisible()
    const form = within(
      await screen.findByRole('form', { name: 'Текст материала' }),
    )
    for (const [label, value] of [
      ['Тип материала', content.kind],
      ['Slug', content.slug],
      ['Редакционный код', content.editorial_code],
      ['Версия исходника', content.source_version],
      ['Заголовок', content.title],
      ['Краткое описание', content.summary],
      ['Текст (Markdown)', content.body_markdown],
    ]) {
      fireEvent.change(form.getByLabelText(label), { target: { value } })
    }
    const save = form.getByRole('button', { name: 'Сохранить черновик' })
    for (const source of content.sources) {
      fireEvent.click(form.getByRole('button', { name: 'Добавить источник' }))
      fireEvent.change(form.getByLabelText('Название 1'), {
        target: { value: source.title },
      })
      const url = form.getByLabelText('URL 1')
      fireEvent.input(url, { target: { value: 'ftp://example.test/guide' } })
      fireEvent.click(save)
      expect(url).toBeInvalid()
      expect(writes).toEqual([])
      fireEvent.input(url, {
        target: { value: source.url.replace('https://', '') },
      })
    }
    fireEvent.click(save)
    expect(
      await screen.findByRole('button', { name: 'На рецензирование' }),
    ).toBeEnabled()
    expect(writes).toEqual([{ content }])
  },
)

it('opens an exact historical revision read-only, even for an administrator', async () => {
  cabinet('admin', (path) => {
    if (path === base + '/' + id + '/versions/2')
      return Response.json({
        material_id: id,
        version: 2,
        status: 'under_review',
        content: body,
      })
    throw new Error('Unexpected ' + path)
  })
  fireEvent.change(
    await screen.findByLabelText('Номер версии (пусто — текущая)'),
    { target: { value: '2' } },
  )
  await openMaterial()
  expect(
    await screen.findByText('Историческая версия доступна только для чтения.'),
  ).toBeInTheDocument()
  expect(
    screen.queryByRole('button', { name: 'Одобрить' }),
  ).not.toBeInTheDocument()
  expect(screen.queryByText('Удаление материала')).not.toBeInTheDocument()
})

it('publishes the approved version, polling after Kafka acknowledgement without resending the command', async () => {
  let polls = 0
  const writes: unknown[] = []
  cabinet('admin', (path, init) => {
    if (path === base + '/' + id)
      return Response.json({
        material_id: id,
        version: polls > 1 ? 4 : 3,
        status: polls > 1 ? 'published' : 'approved',
        content: body,
      })
    if (path === base + '/' + id + '/publications') {
      writes.push(JSON.parse(String(init.body)))
      expect(init.method).toBe('POST')
      expect(new Headers(init.headers).get('Idempotency-Key')).toBeTruthy()
      return Response.json(
        { operation_id: op, status_url: status },
        { status: 202 },
      )
    }
    if (path === status && ++polls === 1)
      return Response.json({ code: 'NOT_FOUND' }, { status: 404 })
    if (path === status)
      return Response.json({
        operation_id: op,
        state: 'succeeded',
        resources: [
          { resource_type: 'knowledge_article', resource_id: id, version: 4 },
        ],
      })
    throw new Error('Unexpected ' + path)
  })
  await openMaterial()
  fireEvent.click(await screen.findByRole('button', { name: 'Опубликовать' }))
  expect(
    await screen.findByRole(
      'button',
      { name: 'Снять с публикации' },
      { timeout: 4000 },
    ),
  ).toBeInTheDocument()
  expect(writes).toEqual([{ expected_version: 3 }])
  expect(
    screen.queryByRole('button', { name: 'Сохранить черновик' }),
  ).not.toBeInTheDocument()
})

it('requires a real source version when editing a legacy revision and preserves its sources', async () => {
  let write: unknown
  cabinet('editor', (path, init) => {
    if (path === base + '/' + id && init.method === 'PUT') {
      write = JSON.parse(String(init.body))
      return Response.json(
        { operation_id: op, status_url: status },
        { status: 202 },
      )
    }
    if (path === base + '/' + id)
      return Response.json({
        material_id: id,
        version: 2,
        status: 'draft',
        content: { ...body, source_version: null },
      })
    if (path === status)
      return Response.json({
        operation_id: op,
        state: 'rejected',
        error: { code: 'MATERIAL_VERSION_CONFLICT' },
      })
    throw new Error('Unexpected ' + path)
  })
  await openMaterial()
  const form = within(
    await screen.findByRole('form', { name: 'Текст материала' }),
  )
  const version = form.getByLabelText('Версия исходника')
  expect(version).toHaveValue('')
  expect(version).toBeRequired()
  fireEvent.change(version, { target: { value: '2.0' } })
  expect(
    screen.getByRole('button', { name: 'На рецензирование' }),
  ).toBeDisabled()
  fireEvent.click(form.getByRole('button', { name: 'Сохранить черновик' }))
  expect(await screen.findByText(/Материал изменился/)).toBeInTheDocument()
  expect(write).toEqual({
    expected_version: 2,
    content: { ...body, source_version: '2.0' },
  })
  expect(
    screen.queryByRole('button', { name: 'Опубликовать' }),
  ).not.toBeInTheDocument()
})
