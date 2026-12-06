import { useCallback, useState } from 'react'
import { bff } from '@shared/api/client'
import type { AiSettings, AiSettingsUpdate } from '@shared/api/contracts'
import { useBffQuery, useBffCommand } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'

const limits = [
  ['timeout_seconds', 'Время ожидания ответа (секунды)', 0.1, 300, 'any'],
  ['max_output_tokens', 'Максимум токенов в ответе', 1, 8192, 1],
  ['max_history_pairs', 'Максимум пар сообщений в истории', 1, 100, 1],
  ['max_context_chars', 'Максимум символов контекста', 2048, 200000, 1],
] as const

function SettingsForm({
  settings,
  busy,
  save,
  onChange,
}: {
  settings: AiSettings
  busy: boolean
  save: (body: AiSettingsUpdate) => void
  onChange: () => void
}) {
  const [hostname, setHostname] = useState(settings.hostname)
  const [enabled, setEnabled] = useState(settings.enabled)
  const replaceKey =
    settings.has_api_key && hostname.trim() !== settings.hostname
  return (
    <form
      className="admin-settings-form"
      onChange={onChange}
      onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const key = String(data.get('api_key')).trim()
        save({
          enabled,
          hostname: hostname.trim(),
          model: String(data.get('model')).trim(),
          timeout_seconds: Number(data.get('timeout_seconds')),
          max_output_tokens: Number(data.get('max_output_tokens')),
          max_history_pairs: Number(data.get('max_history_pairs')),
          max_context_chars: Number(data.get('max_context_chars')),
          ...(key && { api_key: key }),
        })
      }}
    >
      <fieldset disabled={busy}>
        <legend>Подключение и ограничения</legend>
        <label>
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />{' '}
          Включить ИИ
        </label>
        <label>
          URL провайдера
          <input
            type="url"
            required={enabled}
            value={hostname}
            onChange={(e) => setHostname(e.target.value)}
          />
        </label>
        <label>
          Модель
          <input
            name="model"
            required={enabled}
            defaultValue={settings.model}
          />
        </label>
        {limits.map(([name, label, min, max, step]) => (
          <label key={name}>
            {label}
            <input
              name={name}
              type="number"
              required
              min={min}
              max={max}
              step={step}
              defaultValue={settings[name]}
            />
          </label>
        ))}
        <p>
          {settings.has_api_key
            ? 'API-ключ настроен.'
            : 'API-ключ не настроен.'}
        </p>
        <label>
          Новый API-ключ
          <input
            type="password"
            name="api_key"
            autoComplete="new-password"
            aria-describedby="ai-key-help"
            required={replaceKey || (enabled && !settings.has_api_key)}
            pattern={
              replaceKey || (enabled && !settings.has_api_key)
                ? '.*\\S.*'
                : undefined
            }
          />
        </label>
        <p id="ai-key-help">
          Если URL не меняется, оставьте поле пустым, чтобы сохранить текущий
          ключ. При смене URL провайдера введите новый ключ: прежний ключ не
          должен попасть к другому провайдеру.
        </p>
        <button>Сохранить настройки</button>
      </fieldset>
    </form>
  )
}

export function AiSettingsPanel({ session }: { session: string }) {
  const load = useCallback(
    (signal: AbortSignal) => bff.aiSettings(session, signal),
    [session],
  )
  const query = useBffQuery(load)
  const action = useBffCommand<void>()
  return (
    <section
      className="work-panel work-stack"
      aria-labelledby="ai-settings-title"
    >
      <h2 id="ai-settings-title">Настройки ИИ</h2>
      {query.state.status === 'success' ? (
        <SettingsForm
          settings={query.state.data}
          busy={action.busy}
          onChange={action.reset}
          save={(body) => {
            void action.run(async (signal) => {
              await bff.updateAiSettings(session, body, signal)
              if (!signal.aborted) query.reload()
            }, false)
          }}
        />
      ) : (
        <RequestStatus {...query.state} onRetry={query.reload} />
      )}
      <RequestStatus {...action.state} />
      {action.state.status === 'success' && (
        <p role="status">Настройки сохранены.</p>
      )}
    </section>
  )
}
