import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { useBffCommand } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { useState } from 'react'
import {
  PatientPersonalInformation,
  type PersonalInformationDraft,
} from './PatientPersonalInformation'
import { PatientData } from './PatientData'

const operationId = '01980000-0000-7000-8000-000000000001'
afterEach(() => vi.unstubAllGlobals())
function Harness({
  snils = null,
  ...personal
}: {
  snils?: string | null
  first_name?: string
  last_name?: string
  email?: string
}) {
  const command = useBffCommand<unknown>()
  const [draft, setDraft] = useState<PersonalInformationDraft>({})
  return (
    <>
      <PatientPersonalInformation
        profile={{ snils, ...personal }}
        draft={draft}
        setDraft={setDraft}
        session="session"
        busy={command.busy}
        save={(task) => void command.run(task)}
      />
      <RequestStatus
        {...command.state}
        onRetry={command.retryable ? command.retry : undefined}
      />
      {command.state.status === 'success' && <p>Saved</p>}
    </>
  )
}
function endpoint(rejected = false) {
  const writes: { body: unknown; session: string | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/personal-information/edit') {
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
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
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
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Saved')
  expect(writes[0].body).toEqual({ snils: null })
})
it('rejects invalid format without sending a command', async () => {
  const writes = endpoint()
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '123-45' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('XXX-XXX-XXX XX')
  expect(writes).toEqual([])
})
it('shows a meaningful uniqueness refusal', async () => {
  endpoint(true)
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00100200304' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Этот СНИЛС уже используется',
  )
})

it('edits names, login email and optional SNILS in one patch', async () => {
  const writes = endpoint()
  render(
    <Harness first_name="Иван" last_name="Иванов" email="old@example.test" />,
  )
  fireEvent.change(screen.getByLabelText('Имя'), { target: { value: 'Анна' } })
  fireEvent.change(screen.getByLabelText('Фамилия'), {
    target: { value: 'Петрова' },
  })
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'new@example.test' },
  })
  fireEvent.change(screen.getByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00100200304' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Saved')
  expect(writes).toEqual([
    {
      body: {
        first_name: 'Анна',
        last_name: 'Петрова',
        email: 'new@example.test',
        snils: '001-002-003 04',
      },
      session: 'session',
    },
  ])
  expect(
    screen.getByText('Эта почта используется для входа в аккаунт.'),
  ).toBeInTheDocument()
})

it('does not force unknown legacy email or resend unchanged fields', async () => {
  const writes = endpoint()
  render(<Harness first_name="Иван" last_name="Иванов" />)
  expect(
    screen.getByText(
      'Текущий адрес не отображается. Оставьте поле пустым, чтобы сохранить адрес для входа.',
    ),
  ).toBeInTheDocument()
  expect(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  ).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Фамилия'), {
    target: { value: 'Петров' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Saved')
  expect(writes[0].body).toEqual({ last_name: 'Петров' })
})

it('rejects login email without a domain dot and accepts its correction', async () => {
  const writes = endpoint()
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'mail@localhost' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Проверьте имя, фамилию и электронную почту',
  )
  expect(writes).toEqual([])
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'mail@example.test' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Saved')
  expect(writes[0].body).toEqual({ email: 'mail@example.test' })
})

it.each([
  ['Имя', '   '],
  ['Фамилия', ''],
  ['Электронная почта', 'invalid-email'],
])(
  'validates changed %s without sending an invalid patch',
  async (label, value) => {
    const writes = endpoint()
    render(
      <Harness first_name="Имя" last_name="Фамилия" email="old@example.test" />,
    )
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
    fireEvent.click(
      screen.getByRole('button', { name: 'Сохранить личные данные' }),
    )
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Проверьте имя, фамилию и электронную почту',
    )
    expect(writes).toEqual([])
  },
)

it('merges refreshed untouched fields without replacing personal drafts', async () => {
  const view = render(<Harness first_name="Старое" />)
  fireEvent.change(screen.getByLabelText('Имя'), {
    target: { value: 'Черновик' },
  })
  view.rerender(<Harness first_name="Старое" email="known@example.test" />)
  expect(screen.getByLabelText('Имя')).toHaveValue('Черновик')
  expect(screen.getByLabelText('Электронная почта')).toHaveValue(
    'known@example.test',
  )
  view.rerender(<Harness first_name="Черновик" email="known@example.test" />)
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: 'Сохранить личные данные' }),
    ).toBeDisabled(),
  )
  view.rerender(<Harness first_name="Обновлено" email="known@example.test" />)
  expect(screen.getByLabelText('Имя')).toHaveValue('Обновлено')
})

it('retains the personal draft through a failed profile reload and retry', async () => {
  let reads = 0
  let writes = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string) => {
      if (path === '/api/v1/me/onboarding') {
        reads++
        if (reads === 2)
          return Response.json({ code: 'UNAVAILABLE' }, { status: 503 })
        return Response.json({
          name: 'Patient',
          first_name: 'Сохранено',
          completed: true,
          diagnosis: null,
          snils: null,
          medications: [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      }
      if (path === '/api/v1/me/reminder-settings') {
        writes++
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      if (path.startsWith('/api/v1/operations/'))
        return Response.json({ operation_id: operationId, state: 'succeeded' })
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  fireEvent.change(await screen.findByLabelText('Имя'), {
    target: { value: 'Черновик' },
  })
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'draft@example.test' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить настройки' }))
  const retry = await screen.findByRole('button', { name: 'Повторить' })
  expect(reads).toBe(2)
  expect(writes).toBe(1)
  expect(screen.queryByLabelText('Имя')).not.toBeInTheDocument()
  fireEvent.click(retry)
  expect(await screen.findByLabelText('Имя')).toHaveValue('Черновик')
  expect(screen.getByLabelText('Электронная почта')).toHaveValue(
    'draft@example.test',
  )
  expect(reads).toBe(3)
  expect(writes).toBe(1)
})

it('completes clinical onboarding without resubmitting long saved personal names', async () => {
  const firstName = 'А'.repeat(120)
  const lastName = 'Б'.repeat(120)
  let completed = false
  let clinicalBody: Record<string, unknown> | undefined
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/onboarding' && init?.method === 'PUT') {
        clinicalBody = JSON.parse(String(init.body))
        if (
          typeof clinicalBody?.name === 'string' &&
          clinicalBody.name.length > 120
        )
          return Response.json({ code: 'VALIDATION_ERROR' }, { status: 422 })
        completed = true
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      if (path === '/api/v1/me/onboarding')
        return Response.json({
          name: lastName + ' ' + firstName,
          first_name: firstName,
          last_name: lastName,
          completed,
          diagnosis: null,
          snils: null,
          medications: [],
          reminders: { enabled: false, timezone: 'UTC', channels: [] },
        })
      if (path.startsWith('/api/v1/operations/'))
        return Response.json({ operation_id: operationId, state: 'succeeded' })
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    }),
  )
  render(
    <MemoryRouter>
      <PatientData session="session" />
    </MemoryRouter>,
  )
  fireEvent.change(await screen.findByLabelText('Диагноз (необязательно)'), {
    target: { value: 'Diagnosis' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить профиль' }))
  await waitFor(() => expect(clinicalBody).toBeDefined())
  expect(clinicalBody).not.toHaveProperty('name')
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: 'Сохранить профиль' }),
    ).not.toBeInTheDocument(),
  )
  expect(screen.getByLabelText('Имя')).toHaveValue(firstName)
  expect(screen.getByLabelText('Фамилия')).toHaveValue(lastName)
})

it('keeps edits during pending status and retries polling without another write', async () => {
  let finish: (response: Response) => void = () => {
    throw Error('No pending poll')
  }
  const writes: unknown[] = []
  let polls = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/personal-information/edit') {
        writes.push(JSON.parse(String(init?.body)))
        return Response.json(
          {
            operation_id: operationId,
            status_url: '/api/v1/operations/cabinet/' + operationId,
          },
          { status: 202 },
        )
      }
      polls++
      if (polls === 1)
        return new Promise<Response>((resolve) => {
          finish = resolve
        })
      return Response.json({ operation_id: operationId, state: 'succeeded' })
    }),
  )
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('Имя'), {
    target: { value: 'Первое' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Запрос принят. Ожидаем завершения…')
  expect(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  ).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Имя'), {
    target: { value: 'Следующее' },
  })
  finish(Response.json({ code: 'UNAVAILABLE' }, { status: 503 }))
  fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))
  await screen.findByText('Saved')
  expect(screen.getByLabelText('Имя')).toHaveValue('Следующее')
  expect(writes).toEqual([{ first_name: 'Первое' }])
})

it('allows correcting a conflicting email without losing the remaining draft', async () => {
  const writes: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/personal-information/edit') {
        writes.push(JSON.parse(String(init?.body)))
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
        state: writes.length === 1 ? 'rejected' : 'succeeded',
        error: { code: 'EMAIL_ALREADY_EXISTS' },
      })
    }),
  )
  render(<Harness />)
  fireEvent.change(screen.getByLabelText('Имя'), {
    target: { value: 'Черновик' },
  })
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'taken@example.test' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Эта электронная почта уже используется',
  )
  fireEvent.change(screen.getByLabelText('Электронная почта'), {
    target: { value: 'free@example.test' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
  await screen.findByText('Saved')
  expect(writes).toEqual([
    { first_name: 'Черновик', email: 'taken@example.test' },
    { first_name: 'Черновик', email: 'free@example.test' },
  ])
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
      screen.getByRole('button', { name: 'Сохранить личные данные' }),
    ).toBeDisabled()
  },
)

it('keeps the clinical diagnosis draft when personal information is saved', async () => {
  let snils: string | null = null
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/me/personal-information/edit') {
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
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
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
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: 'Сохранить профиль' }),
    ).not.toBeInTheDocument(),
  )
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
      if (path === '/api/v1/me/personal-information/edit') {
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
  fireEvent.change(await screen.findByLabelText('СНИЛС (необязательно)'), {
    target: { value: '00900800706' },
  })
  fireEvent.click(
    screen.getByRole('button', { name: 'Сохранить личные данные' }),
  )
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
