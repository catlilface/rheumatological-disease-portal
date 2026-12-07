import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { t } from '@shared/i18n'
import App from './App'

const email = 'patient@example.test'
const password = 'example-password'
const principal = {
  kind: 'member',
  has_medical_consent: true,
  roles: ['patient'],
  session_id: 'test-session',
}
const policy = {
  version: 'test-v1',
  text: 'Example consent',
  document_url: '/policy/personal-info-agreement.pdf',
}

afterEach(() => vi.unstubAllGlobals())

function renderCabinet() {
  render(
    <MemoryRouter initialEntries={['/cabinet']}>
      <App />
    </MemoryRouter>,
  )
}

it('retries registration with the same key after a network error and an expired guest session', async () => {
  let signedIn = false
  let guestAccessValid = true
  const guestAtRegistration: boolean[] = []
  const keys: string[] = []
  const requests: {
    body: unknown
    marker: string | null
    credentials?: RequestCredentials
  }[] = []
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    switch (path) {
      case '/api/v1/auth/session':
        return signedIn
          ? Response.json(principal)
          : guestAccessValid
            ? Response.json({ ...principal, kind: 'guest', roles: [] })
            : Response.json({ code: 'SESSION_REQUIRED' }, { status: 401 })
      case '/api/v1/auth/session/refresh':
        guestAccessValid = true
        return Response.json({})
      case '/api/v1/auth/medical-data-policy':
        return Response.json(policy)
      case '/api/v1/auth/registrations': {
        const headers = new Headers(init?.headers)
        guestAtRegistration.push(guestAccessValid)
        keys.push(headers.get('Idempotency-Key') ?? '')
        requests.push({
          body: JSON.parse(String(init?.body)),
          marker: headers.get('X-Portal-Request'),
          credentials: init?.credentials,
        })
        if (keys.length === 1) throw new TypeError('Network interrupted')

        signedIn = true
        return Response.json(principal, { status: 201 })
      }
      case '/api/v1/me/onboarding':
        return Response.json({
          completed: false,
          diagnosis: null,
          medications: [],
          reminders: {},
        })
      case '/api/v1/me/screening-results?limit=20&offset=0':
        return Response.json({ items: [], total: 0, limit: 20 })
      default:
        return Response.json({}, { status: 404 })
    }
  })
  vi.stubGlobal('fetch', fetcher)
  renderCabinet()
  fireEvent.click(
    await screen.findByRole('button', { name: t('auth.createAccount') }),
  )
  const form = await screen.findByRole('group', {
    name: t('auth.createAccount'),
  })
  const fields = within(form)
  expect(
    fields.getByRole('link', { name: t('auth.policyDocument') }),
  ).toHaveAttribute('href', policy.document_url)
  fireEvent.input(fields.getByLabelText(t('cabinet.email')), {
    target: { value: email },
  })
  fireEvent.input(
    fields.getByLabelText(t('cabinet.password'), { exact: true }),
    { target: { value: password } },
  )
  const confirmation = fields.getByLabelText(t('auth.passwordConfirmation'))
  const primaryPassword = fields.getByLabelText(t('cabinet.password'), {
    exact: true,
  })
  expect(primaryPassword).toHaveAttribute('type', 'password')
  fireEvent.click(
    fields.getByRole('button', {
      name: t('auth.showPassword', { field: t('cabinet.password') }),
    }),
  )
  expect(primaryPassword).toHaveAttribute('type', 'text')
  expect(primaryPassword).toHaveAttribute('spellcheck', 'false')
  expect(primaryPassword).toHaveAttribute('autocapitalize', 'none')
  expect(primaryPassword).toHaveValue(password)
  expect(confirmation).toHaveAttribute('type', 'password')
  fireEvent.click(
    fields.getByRole('button', {
      name: t('auth.showPassword', { field: t('auth.passwordConfirmation') }),
    }),
  )
  expect(confirmation).toHaveAttribute('type', 'text')
  fireEvent.click(
    fields.getByRole('button', {
      name: t('auth.hidePassword', { field: t('cabinet.password') }),
    }),
  )
  expect(primaryPassword).toHaveAttribute('type', 'password')
  fireEvent.input(confirmation, { target: { value: 'different-password' } })
  fireEvent.click(
    fields.getByRole('checkbox', { name: t('auth.acceptConsent') }),
  )
  const submit = fields.getByRole('button', { name: t('auth.createAccount') })
  fireEvent.click(submit)
  expect(
    await screen.findByText(t('auth.passwordMismatch')),
  ).toBeInTheDocument()
  expect(keys).toHaveLength(0)
  guestAccessValid = false // Access cookie expired while the form was open.
  fireEvent.input(confirmation, { target: { value: password } })
  fireEvent.click(submit)
  expect(await screen.findByText(t('api.error'))).toBeInTheDocument()
  fireEvent.input(confirmation, { target: { value: 'different-password' } })
  fireEvent.input(confirmation, { target: { value: password } })
  const consent = fields.getByRole('checkbox', {
    name: t('auth.acceptConsent'),
  })
  fireEvent.click(consent)
  fireEvent.click(consent)
  fireEvent.click(submit)
  expect(await screen.findByLabelText(t('cabinet.name'))).toBeInTheDocument()
  expect(await screen.findByText(t('cabinet.noResults'))).toBeInTheDocument()
  expect(guestAtRegistration).toEqual([true, true])
  expect(keys).toHaveLength(2)
  expect(keys[0]).toMatch(/^[a-f0-9-]{36}$/)
  expect(keys[1]).toBe(keys[0])
  expect(requests[1]).toEqual({
    body: {
      email,
      password,
      medical_data_consent: { accepted: true, version: policy.version },
    },
    marker: '1',
    credentials: 'include',
  })
})

it('hides patient data on withdrawal and restores it after consent is renewed', async () => {
  let consent = true
  const submissions: string[] = []
  const latest = { ...policy, version: 'test-v2', text: 'Updated consent' }
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/auth/session')
      return Response.json({ ...principal, has_medical_consent: consent })
    if (path === '/api/v1/auth/medical-data-policy')
      return Response.json(submissions.length ? latest : policy)
    if (path === '/api/v1/me/medical-data-consent' && init?.method === 'PUT') {
      expect(new Headers(init.headers).get('X-Portal-Session')).toBe(
        principal.session_id,
      )
      const { version, accepted } = JSON.parse(String(init.body))
      expect(accepted).toBe(true)
      submissions.push(version)
      if (version !== latest.version)
        return Response.json(
          { code: 'CONSENT_VERSION_MISMATCH' },
          { status: 422 },
        )
      consent = true
      return new Response(null, { status: 204 })
    }
    if (
      path === '/api/v1/me/medical-data-consent' &&
      init?.method === 'DELETE'
    ) {
      expect(new Headers(init.headers).get('X-Portal-Session')).toBe(
        principal.session_id,
      )
      consent = false
      return new Response(null, { status: 204 })
    }
    if (!consent)
      return Response.json({ code: 'CONSENT_REQUIRED' }, { status: 403 })
    if (path === '/api/v1/me/onboarding')
      return Response.json({
        completed: true,
        name: 'Пациент А',
        medications: [],
        reminders: {},
      })
    return Response.json({ items: [], total: 0, limit: 20 })
  })
  renderCabinet()
  await screen.findByText('Пациент А')
  const submit = screen.getByRole('button', { name: 'Отозвать согласие' })
  expect(submit).toBeDisabled()
  fireEvent.click(
    screen.getByLabelText(
      'Подтверждаю отзыв согласия на обработку медицинских данных',
    ),
  )
  fireEvent.click(submit)
  await screen.findByRole('heading', { name: t('cabinet.medicalConsent') })
  expect(screen.queryByText('Пациент А')).not.toBeInTheDocument()
  fireEvent.click(
    await screen.findByRole('checkbox', { name: t('cabinet.acceptConsent') }),
  )
  fireEvent.click(
    screen.getByRole('button', { name: t('cabinet.saveConsent') }),
  )
  await screen.findByText(latest.text)
  const checkbox = screen.getByRole('checkbox', {
    name: t('cabinet.acceptConsent'),
  })
  expect(checkbox).not.toBeChecked()
  expect(submissions).toEqual([policy.version])
  fireEvent.click(checkbox)
  fireEvent.click(
    screen.getByRole('button', { name: t('cabinet.saveConsent') }),
  )
  expect(await screen.findByText('Пациент А')).toBeInTheDocument()
  expect(submissions).toEqual([policy.version, latest.version])
})

it('allows an administrator to assign a role through IAM using the current session', async () => {
  const requests: RequestInit[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/admin/account-role') {
      requests.push(init!)
      return new Response(null, { status: 204 })
    }
    if (path === '/api/v1/content/review-queue?limit=20&offset=0')
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    if (path !== '/api/v1/auth/session') throw new Error('Unexpected ' + path)
    return Response.json({ ...principal, kind: 'staff', roles: ['admin'] })
  })
  renderCabinet()
  fireEvent.click(
    await screen.findByRole('link', { name: 'Пользователи и роли' }),
  )
  const form = within(
    await screen.findByRole('form', { name: 'Управление ролями' }),
  )
  fireEvent.change(form.getByLabelText('Email пользователя'), {
    target: { value: email },
  })
  fireEvent.change(form.getByLabelText('Новая роль'), {
    target: { value: 'editor' },
  })
  fireEvent.click(form.getByRole('button', { name: 'Назначить роль' }))
  expect(await screen.findByText('Роль назначена.')).toBeInTheDocument()
  expect(requests).toHaveLength(1)
  expect(requests[0].method).toBe('PUT')
  expect(new Headers(requests[0].headers).get('X-Portal-Session')).toBe(
    principal.session_id,
  )
  expect(JSON.parse(String(requests[0].body))).toEqual({
    email,
    role: 'editor',
  })
})

it('shows invalid credentials and permits a corrected sign-in', async () => {
  let signedIn = false
  const attempts: unknown[] = []
  let rejectSignIn!: () => void
  const firstAttempt = new Promise<void>((resolve) => {
    rejectSignIn = resolve
  })
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path.startsWith('/api/v1/content/materials?'))
      return Response.json({ items: [], total: 0, limit: 20, offset: 0 })
    if (path === '/api/v1/auth/session' && init?.method === 'POST') {
      attempts.push(JSON.parse(String(init.body)))
      if (attempts.length === 1) {
        await firstAttempt
        return Response.json({ code: 'INVALID_CREDENTIALS' }, { status: 401 })
      }
      signedIn = true
      return Response.json({ ...principal, kind: 'staff', roles: ['editor'] })
    }
    if (signedIn)
      return Response.json({ ...principal, kind: 'staff', roles: ['editor'] })
    return Response.json({ code: 'SESSION_REQUIRED' }, { status: 401 })
  })
  renderCabinet()
  const form = await screen.findByRole('group', { name: t('auth.signIn') })
  fireEvent.input(within(form).getByLabelText(t('cabinet.email')), {
    target: { value: email },
  })
  const field = within(form).getByLabelText(t('cabinet.password'))
  fireEvent.input(field, { target: { value: 'incorrect' } })
  fireEvent.click(
    within(form).getByRole('button', {
      name: t('auth.showPassword', { field: t('cabinet.password') }),
    }),
  )
  expect(field).toHaveAttribute('type', 'text')
  expect(field).toHaveValue('incorrect')
  const submit = within(form).getByRole('button', { name: t('cabinet.login') })
  fireEvent.click(submit)
  const registration = screen.getByRole('button', {
    name: t('auth.createAccount'),
  })
  expect(registration).toBeDisabled()
  fireEvent.click(registration)
  expect(form).toBeInTheDocument()
  rejectSignIn()
  expect(
    await screen.findByText(t('auth.invalidCredentials')),
  ).toBeInTheDocument()
  fireEvent.input(field, { target: { value: password } })
  fireEvent.click(submit)
  fireEvent.click(await screen.findByRole('button', { name: 'Меню аккаунта' }))
  expect(
    await screen.findByRole('button', { name: t('cabinet.logout') }),
  ).toBeInTheDocument()
  expect(attempts).toEqual([
    { email, password: 'incorrect' },
    { email, password },
  ])
})
it('requires a new consent after the server changes its policy version', async () => {
  let version = policy.version
  const submitted: unknown[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/auth/session') {
      return Response.json({ ...principal, kind: 'guest', roles: [] })
    }
    if (path === '/api/v1/auth/medical-data-policy') {
      return Response.json({ ...policy, version })
    }
    if (path === '/api/v1/auth/registrations') {
      submitted.push(JSON.parse(String(init?.body)).medical_data_consent)
      version = 'test-v2'
      return Response.json(
        { code: 'CONSENT_VERSION_MISMATCH' },
        { status: 400 },
      )
    }
    return Response.json({}, { status: 404 })
  })
  renderCabinet()
  fireEvent.click(
    await screen.findByRole('button', { name: t('auth.createAccount') }),
  )
  const form = await screen.findByRole('group', {
    name: t('auth.createAccount'),
  })
  const fields = within(form)
  fireEvent.input(fields.getByLabelText(t('cabinet.email')), {
    target: { value: email },
  })
  fireEvent.input(
    fields.getByLabelText(t('cabinet.password'), { exact: true }),
    { target: { value: password } },
  )
  fireEvent.input(fields.getByLabelText(t('auth.passwordConfirmation')), {
    target: { value: password },
  })
  fireEvent.click(
    fields.getByRole('checkbox', { name: t('auth.acceptConsent') }),
  )
  fireEvent.click(fields.getByRole('button', { name: t('auth.createAccount') }))
  expect(await screen.findByText(t('auth.consentChanged'))).toBeInTheDocument()
  expect(
    fields.getByRole('checkbox', { name: t('auth.acceptConsent') }),
  ).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: t('auth.reloadConsent') }))
  const reloaded = within(
    await screen.findByRole('group', { name: t('auth.createAccount') }),
  )
  expect(
    reloaded.getByRole('checkbox', { name: t('auth.acceptConsent') }),
  ).not.toBeChecked()
  expect(screen.queryByText(t('auth.consentChanged'))).not.toBeInTheDocument()
  expect(submitted).toEqual([{ accepted: true, version: policy.version }])
})
