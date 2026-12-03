import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { useBffCommand } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { PatientSNILS } from './PatientSNILS'
import { PatientData } from './PatientData'

const operationId = '01980000-0000-7000-8000-000000000001'
afterEach(() => vi.unstubAllGlobals())
function Harness({ snils = null }: { snils?: string | null }) {
  const command = useBffCommand<unknown>()
  return (
    <>
      <PatientSNILS
        snils={snils}
        session="session"
        busy={command.busy}
        save={(task) => void command.run(task)}
      />
      <RequestStatus {...command.state} />
      {command.state.status === 'success' && <p>Saved</p>}
    </>
  )
}
function endpoint(rejected = false) {
  const writes: { body: unknown; session: string | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/snils') {
        writes.push({
          body: JSON.parse(String(init?.body)),
          session: new Headers(init?.headers).get('X-Portal-Session'),
        })
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      return Response.json({
        operation_id: operationId,
        state: rejected ? 'rejected' : 'succeeded',
        resources: [],
        updated_at: '2026-12-03T00:00:00Z',
        error: rejected
          ? { code: 'SNILS_ALREADY_EXISTS', message: 'Conflict' }
          : undefined,
      })
    }),
  )
  return writes
}
it('normalizes eleven digits and saves using the current form session', async () => {
  const writes = endpoint()
  render(<Harness />)
  const input = screen.getByLabelText('СНИЛС (необязательно)')
  expect(input).not.toBeRequired()
  fireEvent.change(input, { target: { value: '00100200304' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  await screen.findByText('Saved')
  expect(input).toHaveValue('001-002-003 04')
  expect(writes).toEqual([
    { body: { snils: '001-002-003 04' }, session: 'session' },
  ])
})
it('loads an existing SNILS and allows clearing it', async () => {
  const writes = endpoint()
  render(<Harness snils="001-002-003 04" />)
  const input = screen.getByLabelText('СНИЛС (необязательно)')
  expect(input).toHaveValue('001-002-003 04')
  fireEvent.change(input, { target: { value: '' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  await screen.findByText('Saved')
  expect(writes[0].body).toEqual({ snils: null })
})
it('rejects invalid format without sending a command', async () => {
  const writes = endpoint()
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '123-45' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('XXX-XXX-XXX XX')
  expect(writes).toEqual([])
})
it('shows a meaningful uniqueness refusal', async () => {
  endpoint(true)
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00100200304' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Этот СНИЛС уже используется',
  )
})
it.each([false, true])(
  'keeps SNILS editable when onboarding completed=%s',
  async (completed) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) => {
        if (path.startsWith('/api/v1/me/onboarding'))
          return Response.json({
            name: 'Patient',
            completed,
            diagnosis: null,
            snils: '001-002-003 04',
            medications: [],
            reminders: { enabled: false, timezone: 'UTC', channels: [] },
          })
        return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
      }),
    )
    render(
      <MemoryRouter>
        <PatientData session="session" />
      </MemoryRouter>,
    )
    await waitFor(() =>
      expect(screen.getByLabelText('СНИЛС (необязательно)')).toHaveValue(
        '001-002-003 04',
      ),
    )
    expect(
      screen.getByRole('button', { name: 'Сохранить СНИЛС' }),
    ).toBeEnabled()
  },
)

it('keeps unsaved name and diagnosis when SNILS is saved', async () => {
  let snils: string | null = null
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/snils') {
        snils = JSON.parse(String(init?.body)).snils
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      if (path.startsWith('/api/v1/operations/'))
        return Response.json({
          operation_id: operationId,
          state: 'succeeded',
          resources: [],
          updated_at: '2026-12-03T00:00:00Z',
        })
      if (path === '/api/v1/me/onboarding')
        return Response.json({
          name: '',
          completed: false,
          diagnosis: null,
          snils,
          medications: [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  fireEvent.change(await screen.findByLabelText('Имя'), {
    target: { value: 'Draft name' },
  })
  fireEvent.change(screen.getByLabelText('Диагноз (необязательно)'), {
    target: { value: 'Draft diagnosis' },
  })
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00100200304' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  await waitFor(() =>
    expect(screen.getByLabelText('СНИЛС (необязательно)')).toHaveValue(
      '001-002-003 04',
    ),
  )
  expect(screen.getByLabelText('Имя')).toHaveValue('Draft name')
  expect(screen.getByLabelText('Диагноз (необязательно)')).toHaveValue(
    'Draft diagnosis',
  )
})

it('keeps an unsaved SNILS when onboarding is completed', async () => {
  let completed = false
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/me/onboarding' && init?.method === 'PUT') {
      completed = true
      return Response.json(
        {
          operation_id: operationId,
          status_url: '/api/v1/operations/cabinet/' + operationId,
        },
        { status: 202 },
      )
    }
    if (path.startsWith('/api/v1/operations/'))
      return Response.json({
        operation_id: operationId,
        state: 'succeeded',
        resources: [],
        updated_at: '2026-12-03T00:00:00Z',
      })
    if (path === '/api/v1/me/onboarding')
      return Response.json({
        name: completed ? 'Patient' : '',
        completed,
        diagnosis: null,
        snils: null,
        medications: [],
        reminders: { enabled: false, timezone: 'UTC', channels: [] },
      })
    return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
  })
  vi.stubGlobal('fetch', fetcher)
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  fireEvent.change(await screen.findByLabelText('Имя'), {
    target: { value: 'Patient' },
  })
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00100200304' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить профиль' }))
  await screen.findByText('Patient')
  expect(screen.getByLabelText('СНИЛС (необязательно)')).toHaveValue(
    '00100200304',
  )
})

it('does not reuse the previous patient draft after a session change', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/onboarding') {
        const first =
          new Headers(init?.headers).get('X-Portal-Session') === 'first'
        return Response.json({
          name: '',
          completed: false,
          diagnosis: null,
          snils: first ? '001-002-003 04' : null,
          medications: [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      }
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  const view = render(
    <MemoryRouter>
      <PatientData session="first" />
    </MemoryRouter>,
  )
  expect(await screen.findByLabelText('СНИЛС (необязательно)')).toHaveValue(
    '001-002-003 04',
  )
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00900800706' },
  })
  view.rerender(
    <MemoryRouter>
      <PatientData session="second" />
    </MemoryRouter>,
  )
  await waitFor(() =>
    expect(screen.getByLabelText('СНИЛС (необязательно)')).toHaveValue(''),
  )
})

it('hides the cached profile when its fresh read is denied', async () => {
  let denied = false
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string) => {
      if (path === '/api/v1/me/snils') {
        denied = true
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      if (path.startsWith('/api/v1/operations/'))
        return Response.json({
          operation_id: operationId,
          state: 'succeeded',
          resources: [],
          updated_at: '2026-12-03T00:00:00Z',
        })
      if (path === '/api/v1/me/onboarding') {
        if (denied)
          return Response.json({ code: 'CONSENT_REQUIRED' }, { status: 403 })
        return Response.json({
          name: '',
          completed: false,
          diagnosis: null,
          snils: '001-002-003 04',
          medications: [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      }
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  await screen.findByLabelText('СНИЛС (необязательно)')
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить СНИЛС' }))
  await screen.findByRole('alert')
  expect(
    screen.queryByLabelText('СНИЛС (необязательно)'),
  ).not.toBeInTheDocument()
})

it('refreshes journal data after a cabinet command while keeping the profile mounted', async () => {
  let added = false
  const regimen = {
    name: 'Medicine',
    dose_text: 'Dose',
    local_times: ['00:00'],
    starts_on: '2026-01-01',
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/medications' && init?.method === 'POST') {
        added = true
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      if (path.startsWith('/api/v1/operations/'))
        return Response.json({
          operation_id: operationId,
          state: 'succeeded',
          resources: [],
          updated_at: '2026-12-03T00:00:00Z',
        })
      if (path === '/api/v1/me/onboarding')
        return Response.json({
          name: '',
          completed: false,
          diagnosis: null,
          snils: null,
          medications: added ? [{ medication_id: 'medicine', regimen }] : [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      if (path.startsWith('/api/v1/me/doses'))
        return Response.json({
          items: added
            ? [
                {
                  dose_id: 'dose',
                  medication_id: 'medicine',
                  scheduled_at: '2026-12-03T00:00:00Z',
                  status: 'scheduled',
                },
              ]
            : [],
          total: added ? 1 : 0,
          limit: 20,
          offset: 0,
        })
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  await screen.findByLabelText('СНИЛС (необязательно)')
  await waitFor(() =>
    expect(screen.getAllByText('Записей нет.')).toHaveLength(3),
  )
  fireEvent.change(screen.getByLabelText('Имя'), {
    target: { value: 'Draft name' },
  })
  fireEvent.click(screen.getByText('Добавить препарат', { exact: true }))
  fireEvent.change(screen.getByLabelText('Название препарата'), {
    target: { value: 'Medicine' },
  })
  fireEvent.change(screen.getByLabelText('Дозировка'), {
    target: { value: 'Dose' },
  })
  fireEvent.change(screen.getByLabelText(/Время приёма/), {
    target: { value: '00:00' },
  })
  fireEvent.change(screen.getByLabelText('Дата начала'), {
    target: { value: '2026-01-01' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить препарат' }))
  expect(await screen.findByRole('button', { name: 'Принят' })).toBeEnabled()
  expect(screen.getByLabelText('Имя')).toHaveValue('Draft name')
})
