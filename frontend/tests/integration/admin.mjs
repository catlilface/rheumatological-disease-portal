// Mutates public settings: never run on an ordinary developer or shared installation.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const base = new URL(process.argv[2])
assert.ok(
  base.protocol === 'http:' &&
    ['localhost', '127.0.0.1'].includes(base.hostname) &&
    base.port,
)
assert.equal(process.argv[3], '--disposable-test-stand')
const route = process.env.PORTAL_ADMIN_PATH || '/admin'
const accounts = JSON.parse(
  await readFile(process.env.PORTAL_TEST_OPERATORS, 'utf8'),
)
const browser = await chromium.launch({ channel: 'chrome' })
const url = (p) => new URL(p, base).href
try {
  const staff = await browser.newPage(),
    reader = await browser.newPage(),
    editor = await browser.newPage()
  const requests = []
  staff.on('request', (r) => requests.push(new URL(r.url()).pathname))
  async function login(p, account) {
    await p.goto(url(route))
    await p.getByLabel('Электронная почта').fill(account.email)
    await p.getByLabel('Пароль', { exact: true }).fill(account.password)
    await p.getByRole('button', { name: 'Войти в кабинет' }).click()
  }
  await Promise.all([
    login(staff, accounts.admin),
    login(editor, accounts.editor),
  ])
  await staff.getByRole('heading', { name: 'Администрирование' }).waitFor()
  await editor.getByText('Доступ только для администратора.').waitFor()
  // The cabinet and deployment route share the same administrator workspace.
  await staff.goto(url('/cabinet'))
  await staff.getByRole('heading', { name: 'Администрирование' }).waitFor()
  const sections = staff.getByRole('navigation', {
    name: 'Разделы администрирования',
  })
  assert.equal(
    await sections
      .getByRole('link', { name: 'Библиотека' })
      .getAttribute('href'),
    route,
  )
  await editor.goto(url(route))
  await editor.getByText('Доступ только для администратора.').waitFor()
  const patient = await browser.newPage()
  await patient.goto(url('/cabinet'))
  const created = await patient.evaluate(async () => {
    const post = (path, data) =>
      fetch('/api/v1/auth/' + path, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Portal-Request': '1',
          'Idempotency-Key': crypto.randomUUID(),
        },
        body: data && JSON.stringify(data),
      })
    await post('guest-sessions')
    const policy = await (
      await fetch('/api/v1/auth/medical-data-policy')
    ).json()
    return (
      await post('registrations', {
        email: crypto.randomUUID() + '@patient.example',
        password: crypto.randomUUID(),
        medical_data_consent: { accepted: true, version: policy.version },
      })
    ).ok
  })
  assert.ok(created)
  for (const viewer of [editor, patient]) {
    const status = await viewer.evaluate(async () => {
      const who = await (await fetch('/api/v1/auth/session')).json()
      return (
        await fetch('/api/v1/content/site-settings', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Portal-Request': '1',
            'X-Portal-Session': who.session_id,
            'Idempotency-Key': crypto.randomUUID(),
          },
          body: JSON.stringify({
            field: 'title',
            value: 'Не разрешено',
            expected_version: 0,
          }),
        })
      ).status
    })
    assert.equal(status, 403)
  }
  await staff.getByRole('link', { name: 'Пользователи и роли' }).click()
  const directory = staff.getByRole('region', { name: 'Реестр пользователей' })
  await directory
    .getByLabel('Поиск по точному email')
    .fill(accounts.editor.email)
  await directory.getByRole('button', { name: 'Найти пользователей' }).click()
  const subject = directory.getByRole('button', {
    name: accounts.editor.email,
    exact: true,
  })
  const id = await subject.getAttribute('data-account-id')
  await subject.click()
  const profile = staff.getByRole('dialog', { name: 'Карточка пользователя' })
  await profile.getByText('Материалы пользователя').waitFor()
  await profile
    .getByRole('button', {
      name: /^(Запретить публикации|Снять запрет публикаций)$/,
    })
    .click()
  const reason = staff.getByRole('dialog', {
    name: /^(Запретить публикации|Снять запрет публикаций)$/,
  })
  assert.ok(
    await reason.getByLabel('Причина').evaluate((field) => {
      const dialog = field.closest('[role="dialog"]').getBoundingClientRect()
      const input = field.getBoundingClientRect()
      return (
        input.left - dialog.left >= 16 &&
        dialog.right - input.right >= 16 &&
        dialog.bottom -
          field.form.querySelector('button').getBoundingClientRect().bottom >=
          16
      )
    }),
  )
  await staff.keyboard.press('Escape')
  await reason.waitFor({ state: 'hidden' })
  await profile.waitFor()
  const authorPath = '/api/v1/admin/accounts/' + id + '/content'
  for (const path of ['/api/v1/admin/accounts', authorPath]) {
    for (const viewer of [editor, patient])
      assert.equal((await viewer.request.get(url(path))).status(), 403)
    assert.equal((await reader.request.get(url(path))).status(), 401)
  }
  const author = await (await staff.request.get(url(authorPath))).json()
  assert.ok(author.items.length)
  assert.deepEqual(
    Object.keys(author.items[0]).sort(),
    ['id', 'kind', 'title', 'body', 'status'].sort(),
  )
  assert.ok(
    !requests.some((p) =>
      /^\/api\/v1\/(me|screenings|results|reports)\b/.test(p),
    ),
  )
  await profile.getByRole('button', { name: 'Закрыть' }).click()
  await staff.getByRole('link', { name: 'Оформление сайта' }).click()
  const form = staff.getByRole('region', {
    name: 'Оформление, реквизиты и документы',
  })
  const publish = async (field, value) => {
    await form.getByLabel('Что изменить').selectOption(field)
    if (typeof value === 'string') await form.getByLabel('Значение').fill(value)
    else await form.locator('input[type=file]').setInputFiles(value)
    await form.getByRole('button', { name: 'Опубликовать изменение' }).click()
    await form.getByText('Изменение опубликовано.').waitFor()
  }
  const suffix = randomUUID().slice(0, 8),
    title = 'Тестовый портал ' + suffix,
    address = 'Вымышленный адрес ' + suffix
  await publish('title', title)
  await publish('address', address)
  // Use Chrome's PNG encoder for a tiny well-formed file.
  const image = await staff.evaluate(
    () => document.createElement('canvas').toDataURL('image/png').split(',')[1],
  )
  await publish('logo', {
    name: 'logo.png',
    mimeType: 'image/png',
    buffer: Buffer.from(image, 'base64'),
  })
  await reader.goto(url('/about'))
  await reader.getByText(address, { exact: true }).waitFor()
  await reader.getByRole('banner').getByRole('link', { name: title }).waitFor()
  assert.ok((await reader.title()).includes(title))
  const icon = await reader.locator('link[rel=icon]').getAttribute('href')
  assert.ok(new URL(icon, base).pathname.startsWith('/api/v1/site/files/'))
  assert.equal(
    (await reader.request.get(url(icon))).headers()['content-type'],
    'image/png',
  )
  const consent = await (
    await reader.request.get(url('/api/v1/auth/medical-data-policy'))
  ).json()
  const source = await readFile(
    new URL('../../public/policy/cookies.pdf', import.meta.url),
  )
  let previous
  for (let n = 0; n < 2; n++) {
    const data =
      n === 0
        ? source
        : await readFile(
            new URL('../../public/policy/user-agreement.pdf', import.meta.url),
          )
    await publish('cookies', {
      name: 'cookies.pdf',
      mimeType: 'application/pdf',
      buffer: data,
    })
    const active = await reader.request.get(url('/api/v1/site/legal/cookies'), {
      maxRedirects: 0,
    })
    assert.equal(active.status(), 307)
    const location = active.headers().location
    assert.ok(location.startsWith('/api/v1/site/files/'))
    assert.deepEqual(
      await (await reader.request.get(url(location))).body(),
      data,
    )
    if (previous) {
      assert.notEqual(location, previous)
      assert.deepEqual(
        await (await reader.request.get(url(previous))).body(),
        source,
      )
    }
    previous = location
  }
  assert.deepEqual(
    await (
      await reader.request.get(url('/api/v1/auth/medical-data-policy'))
    ).json(),
    consent,
  )
  if (route !== '/admin') {
    await staff.goto(url('/admin'))
    assert.equal(
      await staff.getByRole('heading', { name: 'Администрирование' }).count(),
      0,
    )
  }
  console.log(
    'PASS: configured route, live role denials, author directory, public branding, operator details, versioned PDFs and unchanged medical consent',
  )
} finally {
  await browser.close()
}
