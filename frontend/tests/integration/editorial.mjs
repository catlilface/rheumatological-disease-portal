// Real browser lifecycle, only against a disposable loopback installation.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = new URL(process.argv[2])
assert.ok(
  origin.protocol === 'http:' &&
    ['localhost', '127.0.0.1'].includes(origin.hostname) &&
    origin.port,
)
const creds = JSON.parse(
  await readFile(process.env.PORTAL_TEST_OPERATORS, 'utf8'),
)
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const editor = await browser.newPage(),
    admin = await browser.newPage(),
    reader = await browser.newPage()
  async function login(p, account) {
    await p.goto(origin.origin + '/cabinet')
    await p.getByLabel('Электронная почта').fill(account.email)
    await p.getByLabel('Пароль', { exact: true }).fill(account.password)
    await p.getByRole('button', { name: 'Войти в кабинет' }).click()
    if (account === creds.admin)
      await p.getByRole('link', { name: 'Администрирование' }).click()
    await p.getByRole('heading', { name: 'Редакция библиотеки' }).waitFor()
  }
  await Promise.all([login(editor, creds.editor), login(admin, creds.admin)])
  const suffix = randomUUID().slice(0, 8),
    slug = 'test-' + suffix,
    title = 'Тест редакции ' + suffix
  await editor.getByRole('link', { name: 'Новая статья' }).click()
  const form = editor.getByRole('form', { name: 'Текст материала' })
  for (const [label, value] of [
    ['Slug', slug],
    ['Редакционный код', 'TEST_' + suffix.toUpperCase()],
    ['Версия исходника', 'test-v1'],
    ['Заголовок', title],
    ['Краткое описание', 'Запись для теста редакции'],
    ['Текст (Markdown)', 'Только для проверки; не клиническая рекомендация.'],
  ])
    await form.getByLabel(label, { exact: true }).fill(value)
  await form.getByRole('button', { name: 'Добавить источник' }).click()
  await form.getByLabel('Название 1').fill('Синтетический источник')
  await form.getByLabel('URL 1').fill('https://editorial.example/test')
  await form.getByRole('button', { name: 'Сохранить черновик' }).click()
  await editor.getByRole('heading', { name: title }).waitFor()
  const id = await editor
    .getByRole('region', { name: 'Редакция библиотеки' })
    .locator('code')
    .innerText()
  await editor.getByRole('button', { name: 'На рецензирование' }).click()
  await editor.getByText(/Версия 2 · На проверке/).waitFor()
  const api = origin.origin + '/api/v1/knowledge-base/articles/' + slug
  assert.equal((await reader.request.get(api)).status(), 404)
  async function open(version) {
    await admin.getByLabel('ID материала').fill(id)
    await admin.getByLabel('Номер версии (пусто — текущая)').fill(version)
    await admin.getByRole('button', { name: 'Открыть материал' }).click()
  }
  await open('1')
  await admin
    .getByText('Историческая версия доступна только для чтения.')
    .waitFor()
  assert.equal(await admin.getByRole('button', { name: 'Одобрить' }).count(), 0)
  assert.equal(
    (
      await editor.request.get(origin.origin + '/api/v1/content/review-queue')
    ).status(),
    403,
  )
  assert.equal(
    (
      await reader.request.get(origin.origin + '/api/v1/content/review-queue')
    ).status(),
    401,
  )
  const queue = admin.getByRole('region', { name: 'К публикации в библиотеке' })
  await queue.getByRole('button', { name: 'Обновить список' }).click()
  await queue.getByRole('button', { name: title, exact: true }).click()
  await admin.getByRole('button', { name: 'Одобрить' }).click()
  await admin.getByRole('button', { name: 'Опубликовать', exact: true }).click()
  await admin.getByRole('button', { name: 'Снять с публикации' }).waitFor()
  assert.equal((await reader.request.get(api)).status(), 200)
  await reader.goto(origin.origin + '/library/' + slug)
  await reader.getByRole('heading', { name: title }).waitFor()
  await admin.getByRole('button', { name: 'Снять с публикации' }).click()
  await admin
    .getByRole('button', { name: 'Снять с публикации' })
    .waitFor({ state: 'hidden' })
  await admin.getByRole('heading', { name: title }).waitFor()
  assert.equal((await reader.request.get(api)).status(), 404)
  console.log(
    'PASS: Chrome draft, review, historical revision, publication, public read and withdrawal',
  )
} finally {
  await browser.close()
}
