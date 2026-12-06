// Run only on a disposable loopback stand after content_setup --create-accounts.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright-core'
const base = new URL(process.argv[2])
assert.ok(
  base.protocol === 'http:' &&
    ['127.0.0.1', 'localhost'].includes(base.hostname) &&
    base.port,
)
assert.equal(process.argv[3], '--disposable-test-stand')
const { admin, editor } = JSON.parse(
  await readFile(process.env.PORTAL_TEST_OPERATORS, 'utf8'),
)
const definition = JSON.parse(
  await readFile(
    new URL(
      '../../../services/screening/tests/fixtures/example_rules.json',
      import.meta.url,
    ),
    'utf8',
  ),
)
definition.id = 'test-' + randomUUID()
const raw = JSON.stringify(definition),
  disclaimer =
    'Синтетическая проверка публикации. Не для клинического использования.'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  async function login(p, account) {
    await p.goto(base.origin + '/cabinet')
    await p.getByLabel('Электронная почта').fill(account.email)
    await p.getByLabel('Пароль', { exact: true }).fill(account.password)
    await p.getByRole('button', { name: 'Войти в кабинет' }).click()
    if (account === admin)
      await p.getByRole('link', { name: 'Администрирование' }).click()
    await p.getByRole('heading', { name: 'Редакция библиотеки' }).waitFor()
  }
  const staff = await browser.newPage(),
    writer = await browser.newPage(),
    visitor = await browser.newPage()
  await Promise.all([login(staff, admin), login(writer, editor)])
  assert.equal(
    await writer.getByRole('button', { name: 'Опубликовать анкету' }).count(),
    0,
  )
  async function attempt(p, payload) {
    return p.evaluate(async (body) => {
      const principal = await (await fetch('/api/v1/auth/session')).json()
      return (
        await fetch('/api/v1/surveys/publications', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Portal-Request': '1',
            'Idempotency-Key': crypto.randomUUID(),
            'X-Portal-Session': principal.session_id,
          },
          body: JSON.stringify(body),
        })
      ).status
    }, payload)
  }
  assert.equal(
    await attempt(writer, {
      definition_json: raw,
      disclaimer_version: 'test-v1',
      disclaimer,
    }),
    403,
  )
  await staff
    .getByRole('navigation', { name: 'Разделы администрирования' })
    .getByRole('link', { name: 'Анкета', exact: true })
    .click()
  const form = staff.getByRole('region', { name: 'Публикация анкеты' })
  await form.getByLabel(/Определение анкеты/).setInputFiles({
    name: 'rules.json',
    mimeType: 'application/json',
    buffer: Buffer.from(raw),
  })
  await form.getByLabel('Версия предупреждения').fill('test-v1')
  await form.getByLabel('Текст предупреждения для пациента').fill(disclaimer)
  const receipt = staff.waitForResponse(
    (r) =>
      r.url() === base.origin + '/api/v1/surveys/publications' &&
      r.status() === 202,
  )
  await form.getByRole('button', { name: 'Опубликовать анкету' }).click()
  const link = form.getByRole('link', { name: 'Открыть анкету' })
  await link.waitFor()
  const { status_url } = await (await receipt).json()
  assert.equal(
    (await writer.request.get(new URL(status_url, base).href)).status(),
    404, // Another subject must not learn that this operation exists.
  )
  await visitor.goto(new URL(await link.getAttribute('href'), base).href)
  await visitor.getByText(disclaimer, { exact: true }).waitFor()
  await visitor.getByRole('button', { name: 'Начать анкету' }).waitFor()
  await form
    .getByLabel('Текст предупреждения для пациента')
    .fill(disclaimer + ' Изменён.')
  await form.getByRole('button', { name: 'Опубликовать анкету' }).click()
  await form.getByText(/Анкета не опубликована/).waitFor()
  await visitor.reload()
  await visitor.getByText(disclaimer, { exact: true }).waitFor()
  console.log(
    'PASS: admin publishes, editor denied, patient reads named version, conflicting wording rejected',
  )
} finally {
  await browser.close()
}
