import { useState } from 'react'
import { bff, BffError } from '@shared/api/client'
import { useBffCommand } from '@shared/api/useBff'
import {
  defaultText,
  fieldLabel,
  fileFields,
  operatorFields,
  useSite,
  siteAsset,
  type SiteField,
} from '@shared/siteSettings'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { FileField } from '@shared/ui/FileField'

function base64(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new BffError('FILE_READ_ERROR'))
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.readAsDataURL(file)
  })
}

export function SiteSettings({ session }: { session: string }) {
  const { settings, ready, failed, reload } = useSite()
  const [field, select] = useState<SiteField>('title')
  const action = useBffCommand<void>()
  const current = settings[field]
  const file = fileFields.some((k) => k === field)
  const version = current?.version ?? 0
  return (
    <section
      className="work-stack admin-settings"
      aria-labelledby="site-settings-heading"
    >
      <h2 id="site-settings-heading">Оформление, реквизиты и документы</h2>
      <div className="work-stack admin-settings__intro">
        <p>
          Публикуйте только открытые сведения. Документы пациентов сюда
          загружать нельзя. Предыдущие версии опубликованных файлов сохраняются.
        </p>
        <p>
          Согласие на обработку медицинских данных связано с регистрацией и не
          заменяется через эту форму.
        </p>
      </div>
      {failed && (
        <p role="alert">
          Не удалось загрузить настройки.{' '}
          <button onClick={reload}>Повторить</button>
        </p>
      )}
      <form
        className="admin-settings-form"
        onChange={action.reset}
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          let submit: ReturnType<typeof bff.publishSetting> | undefined
          void action.run(async (signal, pending) => {
            if (!submit) {
              const prefix = { field, expected_version: version }
              if (file) {
                const f = data.get('file')
                if (!(f instanceof File) || !f.size || f.size > 700 * 1024)
                  throw new BffError('INVALID_SITE_ASSET', 422, false)
                submit = bff.publishSetting(session, {
                  ...prefix,
                  file: await base64(f),
                })
              } else {
                submit = bff.publishSetting(session, {
                  ...prefix,
                  value: String(data.get('value')).trim(),
                })
              }
            }
            await submit(signal, pending)
            if (!signal.aborted) reload()
          })
        }}
      >
        <fieldset disabled={!ready || action.busy || action.retryable}>
          <legend>Публичная настройка</legend>
          <label className="work-field--short">
            <span id="site-field-label">Что изменить</span>
            <select
              className="work-select"
              aria-labelledby="site-field-label"
              value={field}
              onChange={(e) => select(e.target.value as SiteField)}
            >
              <optgroup label="Оформление">
                <option value="title">{fieldLabel('title')}</option>
                <option value="logo">{fieldLabel('logo')}</option>
              </optgroup>
              <optgroup label="Реквизиты оператора">
                {operatorFields.map((f) => (
                  <option key={f} value={f}>
                    {fieldLabel(f)}
                  </option>
                ))}
              </optgroup>
              <optgroup label="Документы">
                {fileFields
                  .filter((f) => f !== 'logo')
                  .map((f) => (
                    <option key={f} value={f}>
                      {fieldLabel(f)}
                    </option>
                  ))}
              </optgroup>
            </select>
          </label>
          <div className="work-stack" key={`${field}:${version}`}>
            {file ? (
              <>
                <FileField
                  label={`Новый файл (${field === 'logo' ? 'PNG, до 2048 × 2048' : 'PDF'}, до 700 КиБ)`}
                  name="file"
                  required
                  accept={field === 'logo' ? 'image/png' : 'application/pdf'}
                />
                {current && (
                  <a href={siteAsset(current.id)}>
                    Открыть опубликованный файл
                  </a>
                )}
              </>
            ) : (
              <label>
                Значение
                <input
                  name="value"
                  defaultValue={current?.value ?? defaultText(field)}
                  required
                  maxLength={field === 'title' ? 100 : 500}
                />
              </label>
            )}
          </div>
          <button>Опубликовать изменение</button>
        </fieldset>
      </form>
      <RequestStatus
        {...action.state}
        errorMessage={
          action.state.status === 'error' &&
          action.state.error instanceof BffError
            ? (
                {
                  SITE_VERSION_CONFLICT:
                    'Настройка уже изменена. Загрузите актуальную версию перед редактированием.',
                  INVALID_SITE_ASSET:
                    'Файл не принят. Проверьте формат и размер.',
                  INVALID_SITE_SETTING:
                    'Значение не принято. Проверьте выбранное поле и формат.',
                } as Record<string, string>
              )[action.state.error.code]
            : undefined
        }
        onRetry={action.retryable ? action.retry : undefined}
      />
      {action.state.status === 'success' && (
        <p role="status">Изменение опубликовано.</p>
      )}
      {action.state.status === 'error' && (
        <button
          onClick={() => {
            action.reset()
            reload()
          }}
        >
          Загрузить актуальную версию
        </button>
      )}
    </section>
  )
}
