import { Link } from 'react-router'
import { bff, BffError } from '@shared/api/client'
import { useBffCommand } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { FileField } from '@shared/ui/FileField'

export function SurveyPublication({ session }: { session: string }) {
  const action = useBffCommand<{ id: string; version: string }>()
  return (
    <section
      className="work-stack admin-settings"
      aria-labelledby="publish-survey-heading"
    >
      <h2 id="publish-survey-heading">Публикация анкеты</h2>
      <div className="work-stack admin-settings__intro">
        <p>
          Выберите готовый JSON с вопросами и правилами расчёта. Чтобы изменить
          правила, укажите в файле новую версию весов. Публикация не означает
          клинического утверждения.
        </p>
        <p>
          Раздел «Скрининг» показывает анкету с настроенным ID (по умолчанию{' '}
          <code>rheuma_screening_v1</code>). Для анкеты с другим ID после
          публикации появится прямая ссылка.
        </p>
      </div>
      <form
        className="admin-settings-form"
        onChange={action.reset}
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          const file = data.get('definition')
          const version = String(data.get('version')).trim(),
            disclaimer = String(data.get('disclaimer')).trim()
          let submit: ReturnType<typeof bff.publishSurvey> | undefined
          void action.run(async (signal, pending) => {
            if (
              !(file instanceof File) ||
              !file.size ||
              file.size > 128 * 1024 ||
              !version ||
              !disclaimer
            )
              throw new BffError('INVALID_SURVEY_PUBLICATION', 422, false)
            const raw = await file.text()
            let definition
            try {
              definition = JSON.parse(raw)
            } catch {
              throw new BffError('INVALID_SURVEY_PUBLICATION', 422, false)
            }
            if (
              typeof definition?.id !== 'string' ||
              typeof definition.weights_version !== 'string'
            )
              throw new BffError('INVALID_SURVEY_PUBLICATION', 422, false)
            submit ??= bff.publishSurvey(session, raw, version, disclaimer)
            const op = await submit(signal, pending)
            if (
              !op.resources.some(
                (r) => r.resource_type === 'questionnaire_version',
              )
            )
              throw new BffError('INVALID_RESPONSE')
            return { id: definition.id, version: definition.weights_version }
          })
        }}
      >
        <fieldset disabled={action.busy || action.retryable}>
          <legend>Новая версия</legend>
          <FileField
            label="Определение анкеты (JSON, до 128 КиБ)"
            name="definition"
            accept=".json,application/json"
            required
          />
          <label className="work-field--short">
            Версия предупреждения
            <input name="version" maxLength={128} required />
          </label>
          <label>
            Текст предупреждения для пациента
            <textarea name="disclaimer" maxLength={8192} required />
          </label>
          <button>Опубликовать анкету</button>
        </fieldset>
      </form>
      {action.state.status === 'error' &&
      action.state.error instanceof BffError &&
      action.state.error.code === 'INVALID_SURVEY_PUBLICATION' ? (
        <p role="alert">
          Анкета не опубликована. Проверьте формат JSON и правила. Для
          изменённых правил нужна новая версия весов, для изменённого
          предупреждения — новая версия предупреждения.
        </p>
      ) : (
        <RequestStatus
          {...action.state}
          onRetry={action.retryable ? action.retry : undefined}
        />
      )}
      {action.state.status === 'success' && (
        <p role="status">
          Версия {action.state.data.version} опубликована.{' '}
          <Link
            to={
              '/screening?' +
              new URLSearchParams({
                survey_id: action.state.data.id,
                weights_version: action.state.data.version,
              })
            }
          >
            Открыть анкету
          </Link>
          . Для пробного прохождения откройте ссылку в приватном окне как гость.
        </p>
      )}
    </section>
  )
}
