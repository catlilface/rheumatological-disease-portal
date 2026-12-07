import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MyMaterials } from './MyMaterials'

const base = '/api/v1/content/materials?limit=20&offset='
const item = {
  id: '01980000-0000-7000-8000-000000000001',
  kind: 'article',
  title: 'Моя статья',
  body: 'Описание',
  status: 'draft',
  version: 1,
  updated_at: '2026-12-07T10:00:00Z',
  rejection_reason: '',
}
const page = (items = [item], total = items.length, offset = 0) => ({
  items,
  total,
  offset,
  limit: 20,
})
afterEach(() => vi.unstubAllGlobals())

it('loads all server statuses and opens a material without a manually entered ID', async () => {
  const statuses = [
    'draft',
    'under_review',
    'approved',
    'published',
    'rejected',
  ]
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
    expect(new Headers(init.headers).get('X-Portal-Session')).toBe(
      'editor-session',
    )
    return Response.json(
      page(
        statuses.map((status, index) => ({
          ...item,
          id: String(index),
          title: 'Материал ' + index,
          status,
          rejection_reason: status === 'rejected' ? 'Уточните источники.' : '',
        })),
      ),
    )
  })
  const open = vi.fn()
  render(<MyMaterials session="editor-session" revision={0} open={open} />)
  const list = within(await screen.findByRole('list'))
  for (const label of [
    'Черновик',
    'На проверке',
    'Одобрен',
    'Опубликован',
    'Отклонён',
  ])
    expect(list.getByText(label)).toBeVisible()
  expect(list.getByText('Уточните источники.')).toBeVisible()
  fireEvent.click(list.getByRole('button', { name: 'Материал 4' }))
  expect(open).toHaveBeenCalledWith('4')
})

it('filters on the server and resets pagination when the status changes', async () => {
  const fetcher = vi.fn(async (url: string) => {
    if (url === base + '0&status=rejected')
      return Response.json(
        page([{ ...item, title: 'Отклонённая статья', status: 'rejected' }]),
      )
    if (url === base + '20')
      return Response.json(
        page([{ ...item, title: 'Вторая страница' }], 21, 20),
      )
    return Response.json(page([item], 21))
  })
  vi.stubGlobal('fetch', fetcher)
  render(<MyMaterials session="editor" revision={0} open={() => {}} />)
  await screen.findByRole('button', { name: item.title })
  fireEvent.click(screen.getByRole('button', { name: 'Следующие материалы' }))
  await screen.findByRole('button', { name: 'Вторая страница' })
  fireEvent.change(screen.getByLabelText('Статус материала'), {
    target: { value: 'rejected' },
  })
  expect(
    await screen.findByRole('button', { name: 'Отклонённая статья' }),
  ).toBeVisible()
  expect(fetcher.mock.calls.map(([url]) => url)).toContain(
    base + '0&status=rejected',
  )
  expect(
    screen.queryByRole('button', { name: 'Предыдущие материалы' }),
  ).toBeNull()
})

it('refreshes current statuses after the owning operation has completed', async () => {
  let approved = false
  vi.stubGlobal('fetch', async () =>
    Response.json(
      page([{ ...item, status: approved ? 'approved' : 'under_review' }]),
    ),
  )
  const view = render(
    <MyMaterials session="editor" revision={0} open={() => {}} />,
  )
  expect(
    await within(await screen.findByRole('list')).findByText('На проверке'),
  ).toBeVisible()
  approved = true
  view.rerender(<MyMaterials session="editor" revision={1} open={() => {}} />)
  expect(
    await within(screen.getByRole('list')).findByText('Одобрен'),
  ).toBeVisible()
})

it('can manually refresh moderation decisions from another session', async () => {
  let rejected = false
  vi.stubGlobal('fetch', async () =>
    Response.json(
      page([
        {
          ...item,
          status: rejected ? 'rejected' : 'under_review',
          rejection_reason: rejected ? 'Нужны источники.' : '',
        },
      ]),
    ),
  )
  render(<MyMaterials session="editor" revision={0} open={() => {}} />)
  await screen.findByRole('button', { name: item.title })
  rejected = true
  fireEvent.click(
    screen.getByRole('button', { name: 'Обновить мои материалы' }),
  )
  expect(await screen.findByText('Нужны источники.')).toBeVisible()
})

it('discards the previous author list on session change and ignores its late response', async () => {
  let release!: (response: Response) => void
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
    if (new Headers(init.headers).get('X-Portal-Session') === 'first')
      return new Promise<Response>((resolve) => {
        release = resolve
      })
    return Response.json(page([]))
  })
  const view = render(
    <MyMaterials session="first" revision={0} open={() => {}} />,
  )
  await waitFor(() => expect(release).toBeTypeOf('function'))
  view.rerender(<MyMaterials session="second" revision={0} open={() => {}} />)
  expect(await screen.findByText('У вас пока нет материалов.')).toBeVisible()
  await act(async () => release(Response.json(page())))
  expect(screen.queryByRole('button', { name: item.title })).toBeNull()
})

it('reports service failures and retries without substituting sessionStorage data', async () => {
  const fetcher = vi.fn(async () =>
    Response.json({ code: 'CONTENT_UNAVAILABLE' }, { status: 503 }),
  )
  vi.stubGlobal('fetch', fetcher)
  render(<MyMaterials session="editor" revision={0} open={() => {}} />)
  expect(await screen.findByRole('alert')).toBeVisible()
  fetcher.mockImplementation(async () => Response.json(page()))
  fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByRole('button', { name: item.title })).toBeVisible()
})
