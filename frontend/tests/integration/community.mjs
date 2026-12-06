// Real browser against a disposable loopback portal. Uses only synthetic accounts.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright-core'

const origin = new URL(process.env.PORTAL_ORIGIN ?? 'http://localhost:8080')
assert(
  ['localhost', '127.0.0.1'].includes(origin.hostname),
  'loopback test stack required',
)
const { admin } = JSON.parse(
  await readFile(
    process.env.PORTAL_TEST_OPERATORS ?? '../.secrets/content-operators.json',
    'utf8',
  ),
)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const patient = await browser.newPage()
  const moderator = await browser.newPage()
  const publicView = await browser.newPage()
  for (const page of [patient, moderator, publicView])
    await page.goto(new URL('/community', origin).href)
  // Use browser HTTP to set HttpOnly credentials without exposing them to the test.
  await patient.evaluate(async () => {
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
    if (r.status !== 201) throw Error(`test registration: ${r.status}`)
  })
  await moderator.goto(new URL('/cabinet', origin).href)
  await moderator.getByLabel('Электронная почта').fill(admin.email)
  await moderator.getByLabel('Пароль', { exact: true }).fill(admin.password)
  await moderator.getByRole('button', { name: 'Войти в кабинет' }).click()
  await moderator.getByRole('button', { name: 'Меню аккаунта' }).waitFor()

  const title = `Проверка обсуждения ${randomUUID()}`
  await patient.reload()
  await patient.locator('input[name=title]').fill(title)
  const form = patient
    .locator('form')
    .filter({ has: patient.locator('input[name=title]') })
  await form.locator('textarea').fill('Сообщение для проверки модерации')
  await form.getByRole('button').click()
  await form
    .getByText('Тема отправлена на модерацию.', { exact: true })
    .waitFor()
  const topics = await publicView.evaluate(async () => {
    const r = await fetch('/api/v1/community/topics')
    if (!r.ok) throw Error(`public topics: ${r.status}`)
    return (await r.json()).items
  })
  assert(
    !topics.some((topic) => topic.title === title),
    'unmoderated topic became public',
  )

  await moderator.goto(new URL('/moderation', origin).href)
  const item = moderator.getByRole('listitem').filter({ hasText: title })
  const decision = item.getByRole('group', { name: 'Решение по обращению' })
  await decision.locator('select').selectOption('approve')
  await decision.getByRole('button', { name: 'Отправить' }).click()
  await item.waitFor({ state: 'detached' })
  await publicView.reload()
  await publicView.getByRole('link', { name: title }).click()
  await publicView
    .getByText('Сообщение для проверки модерации', { exact: true })
    .waitFor()
  console.log(
    'PASS: patient submission, admin decision, public discussion in Chrome',
  )
} finally {
  await browser.close()
}
