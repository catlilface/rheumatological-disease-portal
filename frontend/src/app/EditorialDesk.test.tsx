import { fireEvent, render, screen, within } from '@testing-library/react'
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
  handler: (path: string, init: RequestInit) => Response,
) {
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    if (path === '/api/v1/auth/session')
      return Response.json({
        kind: 'staff',
        roles: [role],
        session_id: session,
      })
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
  fireEvent.click(await screen.findByRole('button', { name: body.title }))
  expect(await screen.findByRole('button', { name: 'Одобрить' })).toBeEnabled()
  expect(screen.getByLabelText('ID материала')).toHaveValue('')
})

async function openMaterial() {
  fireEvent.change(await screen.findByLabelText('ID материала'), {
    target: { value: id },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Открыть материал' }))
}

it('creates a doctor route and opens the material returned by Content', async () => {
  const content = { ...body, kind: 'doctor_route', section: '', sources: [] }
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
          { resource_type: 'doctor_route', resource_id: id, version: 1 },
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
  fireEvent.click(form.getByRole('button', { name: 'Сохранить черновик' }))
  expect(
    await screen.findByRole('button', { name: 'На рецензирование' }),
  ).toBeEnabled()
  expect(writes).toEqual([{ content }])
})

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
