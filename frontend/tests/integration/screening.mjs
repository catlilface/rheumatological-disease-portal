// --empty checks a clean install. For the other path configure only the disposable
// Screening instance with SCREENING_DEFAULT_SURVEY=example and seed example/v1.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
const base = new URL(process.argv[2])
assert.ok(
  base.protocol === 'http:' &&
    ['localhost', '127.0.0.1'].includes(base.hostname) &&
    base.port,
)
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const page = await browser.newPage()
  await page.goto(base.origin + '/screening')
  if (process.argv[3] === '--empty') {
    await page.getByText('Опубликованной анкеты пока нет.').waitFor()
    assert.equal(
      await page.getByRole('button', { name: 'Начать анкету' }).count(),
      0,
    )
    console.log('PASS: no clinical questionnaire on clean install')
  } else {
    const fixture = await (
      await page.request.get(base.origin + '/api/v1/surveys/current')
    ).json()
    assert.deepEqual(
      [fixture.survey_id, fixture.thresholds_status],
      ['example', 'draft'],
    )
    async function start() {
      await page.getByRole('checkbox').check()
      await page.getByRole('button', { name: 'Начать анкету' }).click()
      await page
        .getByRole('button', { name: 'Прекратить прохождение' })
        .waitFor()
    }
    await start()
    await page.getByRole('button', { name: 'Прекратить прохождение' }).click()
    await page.getByRole('button', { name: 'Отмена' }).click()
    await page.getByRole('button', { name: 'Прекратить прохождение' }).click()
    await page.getByRole('button', { name: 'Подтвердить прекращение' }).click()
    await page.getByText('Прохождение анкеты прекращено.').waitFor()
    await page.reload()
    await page.getByText('Прохождение анкеты прекращено.').waitFor()
    await page.goto(base.origin + '/screening')
    await start()
    await page
      .getByRole('group', { name: /Тестовый красный флаг/ })
      .getByRole('radio', { name: 'Да', exact: true })
      .click()
    await page.getByRole('button', { name: 'Продолжить анкету' }).click()
    await page.getByRole('button', { name: 'Завершить анкету' }).click()
    await page.getByRole('heading', { name: 'Результат анкеты' }).waitFor()
    assert.match(page.url(), /\/results\/[^/]+\/versions\/2$/)
    await page.reload()
    await page.getByRole('heading', { name: 'Результат анкеты' }).waitFor()
    console.log(
      'PASS: Chrome synthetic screening, abandonment confirmation, red flag continuation and immutable result',
    )
  }
} finally {
  await browser.close()
}
