// Real browser against the disposable cabinet test stack (no intercepted requests).
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright-core'
const base = new URL(process.argv[2])
assert.equal(base.hostname, '127.0.0.1')
assert(base.port)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(15000)
  await page.goto(base.origin + '/cabinet')
  await page.getByRole('button', { name: 'Войти в кабинет' }).waitFor()
  await page.evaluate(async () => {
    async function post(path, body) {
      const r = await fetch('/api/v1' + path, {
        method: 'POST',
        headers: {
          'X-Portal-Request': '1',
          'Idempotency-Key': crypto.randomUUID(),
          'Content-Type': 'application/json',
        },
        body: body && JSON.stringify(body),
      })
      if (!r.ok) throw Error(path + ' ' + r.status)
      return r.json()
    }
    if (!(await fetch('/api/v1/auth/session')).ok)
      await post('/auth/guest-sessions')
    const { version } = await (
      await fetch('/api/v1/auth/medical-data-policy')
    ).json()
    await post('/auth/registrations', {
      email: crypto.randomUUID() + '@example.test',
      password: crypto.randomUUID(),
      medical_data_consent: { accepted: true, version },
    })
  })
  await page.reload()
  await page.getByLabel('Уведомления в кабинете').check()
  async function submit(name) {
    const profile = page.waitForResponse(
      (r) =>
        r.request().method() === 'GET' &&
        new URL(r.url()).pathname === '/api/v1/me/onboarding',
    )
    await page.getByRole('button', { name, exact: true }).click()
    assert.equal((await profile).status(), 200)
  }
  const snils = page.getByLabel('СНИЛС (необязательно)')
  const updatedEmail = randomUUID() + '@example.test'
  await page.getByLabel('Имя', { exact: true }).fill('Анна')
  await page.getByLabel('Фамилия', { exact: true }).fill('Петрова')
  await page.getByLabel('Электронная почта', { exact: true }).fill(updatedEmail)
  await page.getByLabel('Диагноз (необязательно)').fill('Draft diagnosis')
  // Keep these distinct from the patients created by the backend flow.
  await snils.fill('10100200304')
  await submit('Сохранить личные данные')
  assert.equal(await snils.inputValue(), '101-002-003 04')
  assert.equal(
    await page.getByLabel('Электронная почта', { exact: true }).inputValue(),
    updatedEmail,
  )
  assert.equal(
    await page.getByLabel('Имя', { exact: true }).inputValue(),
    'Анна',
  )
  assert.equal(
    await page.getByLabel('Фамилия', { exact: true }).inputValue(),
    'Петрова',
  )
  assert.equal(
    await page.getByLabel('Диагноз (необязательно)').inputValue(),
    'Draft diagnosis',
  )
  assert.equal(
    await page.getByLabel('Уведомления в кабинете').isChecked(),
    true,
  )
  await snils.fill('10200300405')
  await submit('Сохранить личные данные')
  await page.reload()
  await snils.waitFor()
  assert.equal(
    await page.getByLabel('Электронная почта', { exact: true }).inputValue(),
    updatedEmail,
  )
  assert.equal(
    await page.getByLabel('Имя', { exact: true }).inputValue(),
    'Анна',
  )
  assert.equal(
    await page.getByLabel('Фамилия', { exact: true }).inputValue(),
    'Петрова',
  )
  assert.equal(await snils.inputValue(), '102-003-004 05')
  await snils.fill('')
  await snils.pressSequentially('001-002-003 045')
  assert.equal(
    await snils.inputValue(),
    '001-002-003 045',
    'SNILS must not be silently truncated',
  )
  await page
    .getByRole('button', { name: 'Сохранить личные данные', exact: true })
    .click()
  await page.getByRole('alert').filter({ hasText: 'XXX-XXX-XXX XX' }).waitFor()
  await snils.fill('123')
  await page
    .getByRole('button', { name: 'Сохранить личные данные', exact: true })
    .click()
  await page.getByRole('alert').filter({ hasText: 'XXX-XXX-XXX XX' }).waitFor()
  await snils.fill('')
  await submit('Сохранить личные данные')
  assert.equal(await snils.inputValue(), '')
  await page.getByLabel('Уведомления в кабинете').check()
  await submit('Сохранить настройки')
  await page.getByText('Добавить препарат', { exact: true }).click()
  await page.getByLabel('Название препарата').fill('UI fixture')
  await page.getByLabel('Дозировка').fill('fixture')
  await page.getByLabel('Время приёма').fill('00:00')
  await page
    .getByLabel('Дата начала')
    .fill(new Date().toISOString().slice(0, 10))
  await submit('Сохранить препарат')
  await submit('Принят')
  await submit('Отметить прочитанным')
  await page.getByText('Прочитано', { exact: false }).waitFor()
  await page.getByRole('button', { name: 'Изменить схему' }).click()
  const edit = page.getByRole('listitem').filter({
    has: page.getByRole('button', { name: 'Остановить расписание' }),
  })
  await edit.getByLabel('Дозировка').fill('updated')
  await edit.getByRole('button', { name: 'Сохранить препарат' }).click()
  await page.getByText('updated', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Изменить схему' }).click()
  await submit('Остановить расписание')
  await page.getByText('Новая запись', { exact: true }).click()
  const form = page
    .locator('details[open] form')
    .filter({ has: page.getByLabel('Дата записи') })
  const day = new Date().toISOString().slice(0, 10)
  await form.getByLabel('Дата записи').fill(day)
  for (const n of await form.getByRole('spinbutton').all()) await n.fill('0')
  await form.getByLabel('Заметки').fill('first')
  await submit('Сохранить запись')
  await page.getByText(day, { exact: true }).click()
  const entry = page.locator('li details[open]')
  await entry.getByLabel('Заметки').fill('second')
  await submit('Сохранить запись')
  await page.getByText(day, { exact: true }).click()
  assert.equal(await entry.getByLabel('Заметки').inputValue(), 'second')
  page.once('dialog', (d) => d.accept())
  await submit('Удалить запись')
  await page.getByText('Новая запись', { exact: true }).waitFor()
  assert.equal(await page.getByText(day, { exact: true }).count(), 0)
  console.log(
    'PASS: Chrome combined personal information name edit and optional SNILS validation/clear, preserved clinical drafts, medication edit/stop, mark, settings, notice read and diary CRUD',
  )
} finally {
  await browser.close()
}
