import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { t } from '@shared/i18n'
import App from './App'

afterEach(() => vi.unstubAllGlobals())

it.each(['admin', 'editor', 'patient', 'guest'])(
  'only requests the article material ID for an admin (role %s)',
  async (role) => {
    const materialId = '01980000-0000-7000-8000-000000000001'
    const idPath = '/api/v1/admin/articles/test-article/material-id'
    const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/knowledge-base/articles/test-article') {
        return Response.json({
          title: 'Тестовая статья',
          body_markdown: 'Текст тестовой статьи',
          reviewer: { display_name: 'Редакция' },
          sources: [],
        })
      }
      if (path === '/api/v1/auth/session') {
        return Response.json({
          kind: role === 'guest' ? 'guest' : 'staff',
          roles: role === 'guest' ? [] : [role],
          session_id: 'article-session',
        })
      }
      if (path === idPath) {
        expect(new Headers(init?.headers).get('X-Portal-Session')).toBe(
          'article-session',
        )
        return Response.json({ material_id: materialId })
      }
      return new Response(null, { status: 404 })
    })
    vi.stubGlobal('fetch', fetcher)
    await act(async () => {
      render(
        <MemoryRouter initialEntries={['/library/test-article']}>
          <App />
        </MemoryRouter>,
      )
    })
    expect(
      await screen.findByRole('heading', { name: 'Тестовая статья' }),
    ).toBeVisible()
    expect(fetcher.mock.calls.map(([path]) => path)).toContain(
      '/api/v1/auth/session',
    )
    if (role === 'admin') {
      expect(await screen.findByText(materialId)).toBeVisible()
      expect(
        screen.getByRole('link', { name: 'Открыть в редакции' }),
      ).toHaveAttribute('href', '/admin?material=' + materialId)
    } else {
      expect(screen.queryByText(materialId)).not.toBeInTheDocument()
      expect(
        screen.queryByRole('link', { name: 'Открыть в редакции' }),
      ).not.toBeInTheDocument()
      expect(fetcher.mock.calls.map(([path]) => path)).not.toContain(idPath)
    }
  },
)

it('abandons an interrupted screening only after confirmation, keeping the urgent result accessible', async () => {
  const id = '01980000-0000-7000-8000-000000000001'
  const sessionPath = '/api/v1/screenings/' + id
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path === sessionPath)
      return Response.json({
        screening_id: id,
        survey_id: 'current-scale',
        weights_version: '2',
        version: 7,
        status: writes.length ? 'abandoned' : 'in_progress',
        interrupted_by_red_flag: true,
        answers: [],
        result: { result_id: id, version: 1 },
      })
    if (path === '/api/v1/surveys/current-scale?weights_version=2')
      return Response.json({
        urgent_notice: 'Срочное предупреждение',
        blocks: [],
      })
    if (path === sessionPath + '/abandonments') {
      writes.push(JSON.parse(String(init?.body)))
      return Response.json(
        { operation_id: id, status_url: '/api/v1/operations/screening/' + id },
        { status: 202 },
      )
    }
    if (path === '/api/v1/operations/screening/' + id)
      return Response.json({
        operation_id: id,
        state: 'succeeded',
        resources: [],
      })
    return new Response(null, { status: 404 })
  })
  render(
    <MemoryRouter initialEntries={['/screening/' + id]}>
      <App />
    </MemoryRouter>,
  )
  fireEvent.click(
    await screen.findByRole('button', { name: 'Прекратить прохождение' }),
  )
  expect(writes).toEqual([])
  fireEvent.click(
    screen.getByRole('button', { name: 'Подтвердить прекращение' }),
  )
  expect(await screen.findByText(t('screening.abandoned'))).toBeInTheDocument()
  expect(writes).toEqual([{ expected_session_version: 7 }])
  expect(
    screen.getByRole('link', { name: t('screening.viewResult') }),
  ).toHaveAttribute('href', '/results/' + id + '/versions/1')
})

it('shows an empty catalog without offering a fixture or a start button', async () => {
  const fetcher = vi.fn(async () =>
    Response.json({ code: 'NOT_FOUND' }, { status: 404 }),
  )
  vi.stubGlobal('fetch', fetcher)
  render(
    <MemoryRouter initialEntries={['/screening']}>
      <App />
    </MemoryRouter>,
  )
  expect(
    await screen.findByText('Опубликованной анкеты пока нет.'),
  ).toBeInTheDocument()
  expect(fetcher.mock.calls.flat()).toContain('/api/v1/surveys/current')
  expect(
    screen.queryByRole('button', { name: t('screening.start') }),
  ).not.toBeInTheDocument()
})

function CurrentPath() {
  const { pathname } = useLocation()
  return <output aria-label="Текущий маршрут">{pathname}</output>
}

it.each([
  ['nav.screening', '/screening'],
  ['nav.library', '/library'],
  ['nav.community', '/community'],
  ['nav.doctor', '/doctor'],
] as const)('opens the MVP page %s from the main navigation', (label, path) => {
  render(
    <MemoryRouter>
      <App />
      <CurrentPath />
    </MemoryRouter>,
  )
  const link = within(
    screen.getByRole('navigation', { name: t('nav.primary') }),
  ).getByRole('link', { name: t(label) })
  fireEvent.click(link)
  expect(screen.getByLabelText('Текущий маршрут')).toHaveTextContent(path)
  expect(link).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('heading', { name: t(label) })).toBeInTheDocument()
})

it('opens the versioned result directly', () => {
  render(
    <MemoryRouter
      initialEntries={[
        '/results/02995529-91a3-4550-aa71-aa9fe798d274/versions/2',
      ]}
    >
      <App />
    </MemoryRouter>,
  )
  expect(
    screen.getByRole('heading', { name: t('result.title') }),
  ).toBeInTheDocument()
})
