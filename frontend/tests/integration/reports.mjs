// Real browser against a disposable loopback frontend; never reuse an account.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = new URL(process.argv[2])
assert.equal(origin.protocol, 'http:')
assert.ok(['localhost', '127.0.0.1'].includes(origin.hostname) && origin.port)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const patient = await browser.newPage()
  await patient.goto(origin.origin + '/cabinet')
  const created = await patient.evaluate(async () => {
    const r = await fetch('/api/v1/auth/registrations', {
      method: 'POST',
      headers: {
        'X-Portal-Request': '1',
        'Idempotency-Key': crypto.randomUUID(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        email: crypto.randomUUID() + '@example.test',
        password: crypto.randomUUID(),
        medical_data_consent: { version: 'demo-medical-v1', accepted: true },
      }),
    })
    return r.status
  })
  assert.equal(created, 201)
  await patient.reload()
  const form = patient.getByRole('group', { name: 'Отчёт для врача' })
  await form.getByLabel('С', { exact: true }).fill('2026-03-01')
  await form.getByLabel('По', { exact: true }).fill('2026-03-31')
  await form.getByRole('button', { name: 'Подготовить PDF' }).click()
  await patient.getByRole('button', { name: 'Скачать PDF' }).waitFor()
  await patient
    .getByRole('button', { name: 'Создать временную ссылку для врача' })
    .click()
  const field = patient.getByLabel('Ссылка на один PDF')
  await field.waitFor()
  const link = await field.inputValue()
  assert.equal(new URL(link).origin, origin.origin)
  assert.equal(new URL(link).pathname, '/shared-report')
  const doctor = await browser.newPage()
  await doctor.goto(link)
  await doctor.getByRole('button', { name: 'Получить PDF' }).click()
  await doctor.getByRole('link', { name: 'Сохранить PDF' }).waitFor()
  assert.equal(new URL(doctor.url()).hash, '')
  await patient.getByRole('button', { name: 'Отозвать ссылку' }).click()
  await patient.getByText('Ссылка отозвана.').waitFor()
  await doctor.goto('about:blank')
  await doctor.goto(link)
  await doctor.getByRole('button', { name: 'Получить PDF' }).click()
  await doctor
    .getByRole('alert')
    .getByText('Срок ссылки истёк или доступ отозван.', { exact: true })
    .or(
      doctor.getByText('Срок ссылки истёк или доступ отозван.', {
        exact: true,
      }),
    )
    .first()
    .waitFor()
  console.log(
    'PASS: patient PDF, fragment redemption in separate browser context, revocation',
  )
} finally {
  await browser.close()
}
