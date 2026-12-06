// Run on a disposable local stack with infra/tests/seed-screening.py applied.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.PORTAL_ORIGIN ?? 'http://localhost:8080'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const patientName = page
    .getByRole('region', { name: 'Профиль пациента', exact: true })
    .getByText('Тестовый пациент', { exact: true })
  const medicationDose = page
    .getByRole('listitem')
    .filter({ has: page.getByText('Тестовый препарат', { exact: true }) })
    .getByText('тест', { exact: true })
  await page.goto(origin + '/cabinet')
  await page.getByRole('button', { name: 'Отклонить необязательные' }).click()
  await page.getByRole('button', { name: 'Войти в кабинет' }).waitFor()
  const email = `${randomUUID()}@example.test`
  const password = randomUUID()
  await page.evaluate(
    async ({ email, password }) => {
      async function api(path, method = 'GET', data) {
        const r = await fetch('/api/v1' + path, {
          method,
          headers:
            method === 'GET'
              ? {}
              : {
                  'Content-Type': 'application/json',
                  'X-Portal-Request': '1',
                  'Idempotency-Key': crypto.randomUUID(),
                },
          body: data === undefined ? undefined : JSON.stringify(data),
        })
        if (!r.ok) throw Error(`${method} ${path}: ${r.status}`)
        return r.json()
      }
      async function command(path, method, body) {
        const receipt = await api(path, method, body)
        const deadline = Date.now() + 30000
        while (Date.now() < deadline) {
          const response = await fetch(receipt.status_url)
          if (response.ok) {
            const op = await response.json()
            if (op.state === 'succeeded') return op.resources
            if (op.state === 'rejected' || op.state === 'failed')
              throw Error(`command rejected: ${op.error?.code}`)
          } else if (response.status !== 404) {
            throw Error(`operation status: ${response.status}`)
          }
          await new Promise((resolve) => setTimeout(resolve, 150))
        }
        throw Error('timed out waiting for the domain operation')
      }
      await api('/auth/guest-sessions', 'POST')
      const survey = await api('/surveys/example')
      const [s] = await command('/screenings', 'POST', {
        survey_id: survey.survey_id,
        weights_version: survey.weights_version,
        disclaimer_version: survey.disclaimer_version,
        disclaimer_accepted: true,
      })
      await command(`/screenings/${s.resource_id}/answers`, 'POST', {
        expected_session_version: 1,
        question_code: 'В1',
        value: true,
      })
      const policy = await api('/auth/medical-data-policy')
      await api('/auth/registrations', 'POST', {
        email,
        password,
        medical_data_consent: { accepted: true, version: policy.version },
      })
    },
    { email, password },
  )
  // Keep the real HttpOnly refresh cookie but simulate an expired access cookie.
  await context.clearCookies({ name: 'portal_session' })
  await page.reload()
  await page.getByLabel('Имя', { exact: true }).fill('Тестовый пациент')
  // Personal information is saved separately from clinical onboarding.
  const savedPersonalInformation = page.waitForResponse(
    (r) =>
      r.request().method() === 'GET' &&
      new URL(r.url()).pathname === '/api/v1/me/onboarding',
  )
  await page.getByRole('button', { name: 'Сохранить личные данные' }).click()
  const profile = await savedPersonalInformation
  assert.equal(profile.status(), 200)
  assert.equal((await profile.json()).first_name, 'Тестовый пациент')
  await page.getByRole('button', { name: 'Сохранить профиль' }).click()
  await patientName.waitFor()
  await page.getByText('Добавить препарат', { exact: true }).click()
  await page.getByLabel('Название препарата').fill('Тестовый препарат')
  await page.getByLabel('Дозировка').fill('тест')
  await page.getByLabel('Время приёма').fill('09:00')
  await page.getByLabel('Дата начала').fill('2026-01-01')
  await page.getByRole('button', { name: 'Сохранить препарат' }).click()
  await medicationDose.waitFor()
  await page
    .getByRole('checkbox', { name: /Подтверждаю отзыв согласия/ })
    .check()
  await page.getByRole('button', { name: 'Отозвать согласие' }).click()
  await page
    .getByRole('heading', { name: 'Согласие на обработку медицинских данных' })
    .waitFor()
  await page
    .getByRole('checkbox', {
      name: 'Я согласен на обработку медицинских данных',
    })
    .check()
  await page.getByRole('button', { name: 'Подтвердить согласие' }).click()
  await patientName.waitFor()
  const cabinetResult = page.getByRole('link', {
    name: 'Результат 1, версия 1',
  })
  await cabinetResult.waitFor()
  const resultHref = await cabinetResult.getAttribute('href')
  const intro = await context.newPage()
  await intro.goto(origin + '/screening')
  const history = intro.getByRole('region', { name: 'Прошлые результаты' })
  const introResult = history.getByRole('link', {
    name: 'Результат 1, версия 1',
  })
  await introResult.waitFor()
  assert.equal(await introResult.getAttribute('href'), resultHref)
  assert(
    (await context.cookies()).some(
      (c) => c.name === 'portal_session' && c.httpOnly && c.secure,
    ),
  )
  await page.getByRole('button', { name: 'Меню аккаунта' }).click()
  await page.getByRole('button', { name: 'Выйти', exact: true }).click()
  await page.getByRole('button', { name: 'Войти в кабинет' }).waitFor()
  await page.getByLabel('Электронная почта').fill(email)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти в кабинет' }).click()
  await page.getByRole('link', { name: 'Результат 1, версия 1' }).click()
  await page.getByRole('heading', { name: 'Результат анкеты' }).waitFor()
  assert.match(page.url(), /\/results\/[^/]+\/versions\/1$/)
  // Generation is disabled on the disposable stack; exercise the browser turn instead.
  const chatPath =
    '/api/v1' + new URL(page.url()).pathname + '/explanation/chat'
  await page.routeWebSocket(
    (url) => url.pathname === chatPath,
    (socket) => {
      socket.onMessage((data) => {
        const request = JSON.parse(data.toString())
        assert.deepEqual(Object.keys(request).sort(), [
          'conversation_id',
          'expected_revision',
          'message',
          'request_id',
        ])
        assert.equal(request.expected_revision, 0)
        socket.send(
          JSON.stringify({
            type: 'completed',
            text: 'Тестовое пояснение результата.',
            revision: 1,
          }),
        )
        socket.close()
      })
    },
  )
  await page.getByRole('button', { name: 'Получить пояснение' }).click()
  await page.getByText('Тестовое пояснение результата.').waitFor()
  await page.getByRole('button', { name: 'Свернуть чат' }).click()
  await page.getByRole('button', { name: 'Подготовить PDF' }).click()
  const downloadButton = page.getByRole('button', { name: 'Скачать PDF' })
  await downloadButton.waitFor()
  await context.clearCookies({ name: 'portal_session' })
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    downloadButton.click(),
  ])
  assert.match(download.suggestedFilename(), /^report-.+\.pdf$/)
  assert.equal(
    (await readFile(await download.path())).subarray(0, 5).toString(),
    '%PDF-',
  )
  // The tabs share cookies, not forms. A switch can beat any focus/broadcast handler.
  const other = await context.newPage()
  await other.goto(origin + '/cabinet')
  await page.goto(origin + '/cabinet')
  await patientName.waitFor()
  await page.getByText('Добавить препарат', { exact: true }).click()
  await page.getByLabel('Название препарата').fill('Старый черновик')
  await page.getByLabel('Дозировка').fill('тест')
  await page.getByLabel('Время приёма').fill('09:00')
  await page.getByLabel('Дата начала').fill('2026-01-01')
  await other.evaluate(async () => {
    const policy = await (
      await fetch('/api/v1/auth/medical-data-policy')
    ).json()
    const r = await fetch('/api/v1/auth/registrations', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Portal-Request': '1',
        'Idempotency-Key': crypto.randomUUID(),
      },
      body: JSON.stringify({
        email: `${crypto.randomUUID()}@example.test`,
        password: crypto.randomUUID(),
        medical_data_consent: { accepted: true, version: policy.version },
      }),
    })
    if (r.status !== 201) throw Error(`second registration: ${r.status}`)
  })
  const rejected = page.waitForResponse(
    (r) =>
      r.url().endsWith('/me/medications') && r.request().method() === 'POST',
  )
  await page
    .getByRole('button', { name: 'Сохранить препарат' })
    .evaluate((button) => button.form.requestSubmit())
  const response = await rejected
  assert.equal(response.status(), 409)
  assert.equal((await response.json()).code, 'SESSION_CHANGED')
  await page.getByLabel('Имя', { exact: true }).waitFor()
  assert.equal(await page.getByLabel('Название препарата').inputValue(), '')
  assert.equal(
    await page.evaluate(
      async () => (await (await fetch('/api/v1/me/medications')).json()).total,
    ),
    0,
  )

  // The second account has no saved screenings, on either surface.
  await intro.reload()
  await history.getByText('Сохранённых результатов пока нет.').waitFor()
  await page.getByText('Сохранённых результатов пока нет.').waitFor()
  assert.equal(await introResult.count(), 0)
  assert.equal(await cabinetResult.count(), 0)

  // A normal sign-out/in must also invalidate the other tab without submitting or refocusing it.
  await other.reload()
  await other.getByRole('button', { name: 'Меню аккаунта' }).click()
  await other.getByRole('button', { name: 'Выйти', exact: true }).click()
  await page.getByRole('button', { name: 'Войти в кабинет' }).waitFor()
  await other.getByRole('button', { name: 'Войти в кабинет' }).waitFor()
  await other.getByLabel('Электронная почта').fill(email)
  await other.getByLabel('Пароль', { exact: true }).fill(password)
  await other.getByRole('button', { name: 'Войти в кабинет' }).click()
  await patientName.waitFor()
  await medicationDose.waitFor()
  await introResult.waitFor()
  assert.equal(await introResult.getAttribute('href'), resultHref)
  assert.equal(await cabinetResult.getAttribute('href'), resultHref)
  console.log(
    'PASS: patient journey, result explanation and cross-tab cabinet isolation',
  )
} finally {
  await browser.close()
}
