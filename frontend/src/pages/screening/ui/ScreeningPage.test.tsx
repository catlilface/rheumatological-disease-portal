import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Principal, Screening, Survey } from '@shared/api/contracts'
import { t } from '@shared/i18n'
import { ScreeningPage, ScreeningSessionPage } from './ScreeningPage'

const surveyPath = '/api/v1/surveys/current'
const guestPath = '/api/v1/auth/guest-sessions'
const screeningsPath = '/api/v1/screenings'
const operationId = 'c41b1ed3-3004-4372-9e09-d649df9ebc22'
const operationPath = '/api/v1/operations/screening/' + operationId
const screeningId = 'ac8cb2e8-746c-4948-af2a-d3cc35418eda'
const answerPath = `${screeningsPath}/${screeningId}/answers`
const answerOperationId = 'fbcc83d5-51f7-4483-9adb-3ba9a505cfbc'
const answerOperationPath = '/api/v1/operations/screening/' + answerOperationId
const sessionToken = 'test-session-token'
const refreshToken = 'test-refresh-token'
const timestamp = '2026-12-03T10:00:00Z'
const survey: Survey = {
  survey_id: 'rheuma_screening_v1',
  weights_version: 'weights-v1',
  disclaimer_version: 'disclaimer-v1',
  disclaimer: 'Информация о скрининге.',
  confirmation_text: 'Я понимаю, что это не медицинская услуга и не диагноз',
  thresholds_status: 'approved',
  urgent_notice: 'Обратитесь за медицинской помощью.',
  blocks: [
    {
      code: 'symptoms',
      title: 'Симптомы',
      red_flag: false,
      interrupt: false,
      questions: [
        {
          code: 'joint_pain',
          text: 'Есть ли боль в суставах?',
          required: true,
          red_flag: false,
          type: 'boolean',
        },
      ],
    },
  ],
  scoring: {
    sum_blocks: ['symptoms'],
    thresholds: { low: [0, 0], medium: [1, 1], high: [2, null] },
    red_flag_overrides: true,
  },
}
const principal: Principal = {
  publication_restriction: { active: false, reason: null, since: null },
  kind: 'guest',
  has_medical_consent: false,
  roles: [],
  session_id: '059adcf6-0756-44ee-89c8-7fd66560fe66',
  session_expires_at: timestamp,
}
const guestCreated = () => {
  const headers = new Headers()
  headers.append(
    'Set-Cookie',
    `portal_session=${sessionToken}; HttpOnly; Secure; SameSite=Lax`,
  )
  headers.append(
    'Set-Cookie',
    `portal_refresh=${refreshToken}; HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth/session`,
  )
  return Response.json(principal, { status: 201, headers })
}
const sessionRequired = () =>
  Response.json(
    {
      code: 'SESSION_REQUIRED',
      message: 'Session required.',
      request_id: 'test-request',
    },
    { status: 401 },
  )
const screeningCreated = () =>
  Response.json({
    operation_id: operationId,
    state: 'succeeded',
    resources: [{ resource_type: 'screening', resource_id: screeningId }],
    updated_at: timestamp,
  })
const answerAccepted = () =>
  Response.json({
    operation_id: answerOperationId,
    state: 'succeeded',
    resources: [],
    updated_at: timestamp,
  })

afterEach(() => vi.unstubAllGlobals())

function CurrentRoute() {
  const { pathname, search, hash } = useLocation()
  return <output aria-label="Адрес анкеты">{pathname + search + hash}</output>
}

function renderIntro({
  existingSession,
  guest = guestCreated,
  operation = screeningCreated,
  answerOperation = answerAccepted,
  loadSurvey = () => Response.json(survey),
}: {
  existingSession?: Principal
  guest?: () => Response | Promise<Response>
  operation?: () => Response | Promise<Response>
  answerOperation?: () => Response | Promise<Response>
  loadSurvey?: () => Response
} = {}) {
  let guestActive = false
  let answerSaved = false
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    switch (`${init?.method ?? 'GET'} ${path}`) {
      case `GET ${surveyPath}`:
        return loadSurvey()
      case 'GET /api/v1/auth/session':
        if (existingSession) return Response.json(existingSession)
        if (guestActive) return Response.json(principal)
        return sessionRequired()
      case 'POST /api/v1/auth/session/refresh':
        return sessionRequired()
      case `POST ${guestPath}`: {
        const response = await guest()
        guestActive = response.status === 201
        return response
      }
      case `POST ${screeningsPath}`:
        if (!guestActive) throw new Error('Screening started without a session')
        return Response.json(
          { operation_id: operationId, status_url: operationPath },
          { status: 202 },
        )
      case `GET ${operationPath}`:
        return operation()
      case `POST ${answerPath}`:
        return Response.json(
          { operation_id: answerOperationId, status_url: answerOperationPath },
          { status: 202 },
        )
      case `GET ${answerOperationPath}`: {
        const response = await answerOperation()
        answerSaved = response.ok
        return response
      }
      case `GET ${screeningsPath}/${screeningId}`:
        return Response.json({
          screening_id: screeningId,
          survey_id: survey.survey_id,
          weights_version: survey.weights_version,
          disclaimer_version: survey.disclaimer_version,
          disclaimer: survey.disclaimer,
          status: 'in_progress',
          version: answerSaved ? 2 : 1,
          interrupted_by_red_flag: false,
          answers: answerSaved
            ? [{ question_code: 'joint_pain', value: true }]
            : [],
          result: null,
        } satisfies Screening)
      case `GET /api/v1/surveys/${survey.survey_id}?weights_version=${survey.weights_version}`:
        return Response.json(survey)
      default:
        throw new Error(`Unexpected request ${path}`)
    }
  })
  vi.stubGlobal('fetch', fetcher)
  render(
    <MemoryRouter initialEntries={['/screening']}>
      <Routes>
        <Route path="/screening" element={<ScreeningPage />} />
        <Route
          path="/screening/:screeningId"
          element={
            <>
              <ScreeningSessionPage />
              <CurrentRoute />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  )
  return (path?: string) =>
    fetcher.mock.calls.filter(([url]) => path === undefined || path === url)
}

function expectOnlyPublicIntro(paths: string[]) {
  // History may check/refresh an existing cookie, but viewing the introduction
  // must not create a guest, start a screening or request patient records.
  expect(paths).toContain('/api/v1/auth/session')
  expect(
    paths.filter(
      (path) =>
        !['/api/v1/auth/session', '/api/v1/auth/session/refresh'].includes(
          path,
        ),
    ),
  ).toEqual([surveyPath])
}

async function introControls() {
  const confirmation = await screen.findByRole('checkbox', {
    name: 'Я понимаю, что это не медицинская услуга и не диагноз',
  })
  const start = screen.getByRole('button', { name: t('screening.start') })
  return { confirmation, start }
}

const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i

function holdResponse() {
  let release!: (response: Response) => void
  const response = new Promise<Response>((resolve) => {
    release = resolve
  })
  return { response, release }
}

it('explains how staff can test a survey without starting a medical session', async () => {
  const calls = renderIntro({
    existingSession: { ...principal, kind: 'staff', roles: ['admin'] },
  })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)
  expect(await screen.findByRole('alert')).toHaveTextContent('приватном окне')
  expect(calls(screeningsPath)).toHaveLength(0)
  expect(calls(guestPath)).toHaveLength(0)
})

it('shows the disclaimer and blocks start until the visitor confirms it', async () => {
  const requests = renderIntro()
  const { confirmation, start } = await introControls()
  expect(screen.getByText(survey.disclaimer)).toBeInTheDocument()
  expect(confirmation).not.toBeChecked()
  expect(start).toBeDisabled()
  fireEvent.click(start)
  fireEvent.click(confirmation)
  expect(start).toBeEnabled()
  fireEvent.click(confirmation)
  expect(start).toBeDisabled()
  fireEvent.click(start)
  expectOnlyPublicIntro(requests().map(([path]) => path))
})

it.each([
  { confirmation_text: 'Другой текст подтверждения' },
  { disclaimer_version: undefined },
])(
  'blocks start when the required disclaimer data is invalid (%j)',
  async (invalid) => {
    const requests = renderIntro({
      loadSurvey: () => Response.json({ ...survey, ...invalid }),
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      t('screening.loadError'),
    )
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: t('screening.start') }),
    ).not.toBeInTheDocument()
    expectOnlyPublicIntro(requests().map(([path]) => path))
  },
)

it('creates a cookie-based guest session and submits the accepted versions before opening the questionnaire', async () => {
  const requests = renderIntro()
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)

  const route = await screen.findByLabelText('Адрес анкеты')
  expect(route.textContent).toBe(`/screening/${screeningId}`)
  expect(
    await screen.findByRole('group', { name: /Есть ли боль в суставах/ }),
  ).toBeInTheDocument()
  const [guest] = requests(guestPath)
  const [screening] = requests(screeningsPath)
  expect(guest?.[1]).toMatchObject({ method: 'POST', credentials: 'include' })
  expect(guest?.[1]?.body).toBeUndefined()
  expect(screening?.[1]).toMatchObject({
    method: 'POST',
    credentials: 'include',
  })
  expect(JSON.parse(String(screening?.[1]?.body))).toEqual({
    survey_id: survey.survey_id,
    weights_version: survey.weights_version,
    disclaimer_version: survey.disclaimer_version,
    disclaimer_accepted: true,
  })
  for (const request of [guest, screening]) {
    const headers = new Headers(request?.[1]?.headers)
    expect(headers.get('X-Portal-Request')).toBe('1')
    expect(headers.get('Idempotency-Key')).toMatch(uuid)
  }
})

it('sends the first answer only in the POST body and keeps credentials out of URLs', async () => {
  const saving = holdResponse()
  const requests = renderIntro({ answerOperation: () => saving.response })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)

  const answer = await screen.findByRole('radio', { name: t('screening.yes') })
  fireEvent.click(answer)
  expect(answer).toBeChecked()
  expect(answer).toBeDisabled()
  expect(screen.getByText(t('screening.saving'))).toBeInTheDocument()
  expect(screen.queryByText(t('api.loading'))).not.toBeInTheDocument()
  expect(screen.queryByText(t('api.pending'))).not.toBeInTheDocument()
  saving.release(answerAccepted())
  await waitFor(() => expect(answer).toBeEnabled())

  expect(answer).toBeChecked()
  expect(screen.queryByText(t('screening.saving'))).not.toBeInTheDocument()
  expect(screen.queryByText('Изменения сохранены.')).not.toBeInTheDocument()
  const [[url, init]] = requests(answerPath)
  expect(url).toBe(`/api/v1/screenings/${screeningId}/answers`)
  expect(init).toMatchObject({ method: 'POST', credentials: 'include' })
  expect(JSON.parse(String(init?.body))).toEqual({
    expected_session_version: 1,
    question_code: 'joint_pain',
    value: true,
  })
  expect(screen.getByLabelText('Адрес анкеты').textContent).toBe(
    `/screening/${screeningId}`,
  )
  for (const [path] of requests()) {
    expect(path).not.toContain('joint_pain')
    expect(path).not.toContain(sessionToken)
    expect(path).not.toContain(refreshToken)
    expect(path).not.toContain(principal.session_id)
  }
})

it('restores the last confirmed answer on error and lets the visitor retry', async () => {
  const requests = renderIntro({
    answerOperation: vi.fn(answerAccepted).mockImplementationOnce(() =>
      Response.json(
        {
          code: 'INTERNAL_ERROR',
          message: 'Unavailable.',
          request_id: 'test-request',
        },
        { status: 500 },
      ),
    ),
  })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)

  const answer = await screen.findByRole('radio', { name: t('screening.yes') })
  fireEvent.click(answer)
  expect(await screen.findByRole('alert')).toHaveTextContent(
    t('screening.answerError'),
  )
  expect(answer).not.toBeChecked()
  fireEvent.click(screen.getByRole('button', { name: t('api.retry') }))

  await waitFor(() => expect(answer).toBeEnabled())
  expect(answer).toBeChecked()
  expect(requests(answerPath)).toHaveLength(1)
})

it('shows waiting and sends each start request only once on repeated clicks', async () => {
  const guest = holdResponse()
  const operation = holdResponse()
  const requests = renderIntro({
    guest: () => guest.response,
    operation: () => operation.response,
  })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)
  fireEvent.click(start)
  expect(screen.getByRole('status')).toHaveTextContent(t('screening.starting'))
  expect(start).toHaveAttribute('aria-busy', 'true')
  expect(start).toBeDisabled()
  expect(confirmation).toBeDisabled()
  guest.release(guestCreated())

  await waitFor(() => expect(requests(operationPath)).toHaveLength(1))
  expect(start).toHaveAttribute('aria-busy', 'true')
  expect(screen.queryByText(t('api.pending'))).not.toBeInTheDocument()
  fireEvent.click(start)
  operation.release(screeningCreated())
  await screen.findByRole('radio', { name: t('screening.yes') })
  expect(requests(guestPath)).toHaveLength(1)
  expect(requests(screeningsPath)).toHaveLength(1)
})

it('shows a guest API error and reuses the guest request key on retry', async () => {
  const guest = vi.fn(guestCreated).mockImplementationOnce(() =>
    Response.json(
      {
        code: 'AUTHORIZATION_UNAVAILABLE',
        message: 'Session service unavailable.',
        request_id: 'test-request',
      },
      { status: 503 },
    ),
  )
  const requests = renderIntro({ guest })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)

  expect(await screen.findByRole('alert')).toHaveTextContent(
    t('screening.startError'),
  )
  expect(requests(screeningsPath)).toHaveLength(0)
  expect(start).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: t('api.retry') }))

  await screen.findByRole('radio', { name: t('screening.yes') })
  const keys = requests(guestPath).map(([, init]) =>
    new Headers(init?.headers).get('Idempotency-Key'),
  )
  expect(keys).toEqual([expect.stringMatching(uuid), keys[0]])
  expect(requests(screeningsPath)).toHaveLength(1)
})

it('requires a new confirmation when the server rejects an outdated disclaimer', async () => {
  const revised = {
    ...survey,
    disclaimer_version: 'disclaimer-v2',
    disclaimer: 'Обновлённая информация о скрининге.',
  }
  const loadSurvey = vi
    .fn(() => Response.json(revised))
    .mockImplementationOnce(() => Response.json(survey))
  const requests = renderIntro({
    loadSurvey,
    operation: () =>
      Response.json({
        operation_id: operationId,
        state: 'rejected',
        resources: [],
        updated_at: timestamp,
        error: {
          code: 'DISCLAIMER_VERSION_MISMATCH',
          message: 'Disclaimer version changed.',
        },
      }),
  })
  const { confirmation, start } = await introControls()
  fireEvent.click(confirmation)
  fireEvent.click(start)

  expect(await screen.findByRole('alert')).toHaveTextContent(
    t('api.disclaimerChanged'),
  )
  fireEvent.click(screen.getByRole('button', { name: t('api.retry') }))
  await screen.findByText(revised.disclaimer)
  const refreshed = await introControls()
  expect(refreshed.confirmation).not.toBeChecked()
  expect(refreshed.start).toBeDisabled()
  expect(requests(screeningsPath)).toHaveLength(1)
})
