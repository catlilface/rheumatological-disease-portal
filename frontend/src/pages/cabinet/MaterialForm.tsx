import { useState, type FormEvent } from 'react'
import type { EditorialBody, MaterialRevision } from '@shared/api/contracts'

function sourceUrl(value: string) {
  const explicitScheme = /^[a-z][a-z\d+.-]*:\/\//i.test(value)
  const address = explicitScheme ? value : 'https://' + value
  if (!/^https?:\/\/[^/?#]/i.test(address) || /[\s\\]/.test(address))
    return undefined

  try {
    const url = new URL(address)
    if (url.username || url.password) return undefined
    if (
      !explicitScheme &&
      !url.hostname.includes('.') &&
      !url.hostname.startsWith('[') &&
      url.hostname !== 'localhost'
    )
      return undefined
    return address
  } catch {
    return undefined
  }
}

export function MaterialForm({
  initial,
  save,
  submitForReview,
}: {
  submitForReview?: () => void
  initial?: MaterialRevision['content']
  save: (body: EditorialBody) => void
}) {
  const [edited, setEdited] = useState(false)
  const [kind, setKind] = useState<EditorialBody['kind']>(
    initial?.kind ?? 'article',
  )
  const [sources, setSources] = useState(() =>
    (initial?.sources ?? []).map((s, key) => ({ ...s, key })),
  )
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const data = new FormData(form)
    const text = (field: string) => String(data.get(field) ?? '').trim()
    const references: EditorialBody['sources'] = []
    for (const { key } of sources) {
      const name = 'url-' + key
      const url = sourceUrl(text(name))
      if (!url) {
        const field = form.elements.namedItem(name)
        if (field instanceof HTMLInputElement) {
          field.setCustomValidity('Введите адрес сайта, например example.org.')
          field.reportValidity()
        }
        return
      }
      references.push({ title: text('title-' + key), url })
    }
    save({
      kind,
      slug: text('slug'),
      editorial_code: text('code'),
      source_version: text('sourceVersion'),
      section:
        kind === 'article' ? (text('section') as EditorialBody['section']) : '',
      disease_tag: text('tag'),
      title: text('title'),
      summary: text('summary'),
      body_markdown: text('body'),
      template_version: text('template'),
      sources: references,
    })
  }
  return (
    <form
      className="work-form-grid editorial-form"
      aria-label="Текст материала"
      onSubmit={submit}
      onChange={() => setEdited(true)}
    >
      <label className="work-field--wide">
        Заголовок
        <input name="title" defaultValue={initial?.title} required />
      </label>
      <label className="work-field--wide">
        Краткое описание
        <textarea
          name="summary"
          rows={3}
          defaultValue={initial?.summary}
          required
        />
      </label>
      <label className="work-field--wide">
        Текст (Markdown)
        <textarea
          name="body"
          rows={15}
          defaultValue={initial?.body_markdown}
          required
        />
      </label>
      <fieldset className="work-form-grid">
        <legend>Реквизиты материала</legend>
        <label>
          Тип материала
          <select
            value={kind}
            disabled={!!initial}
            onChange={(e) => setKind(e.target.value as EditorialBody['kind'])}
          >
            <option value="article">Статья</option>
            <option value="doctor_route">Маршрут к врачу</option>
          </select>
        </label>
        <label>
          Slug
          <input
            name="slug"
            defaultValue={initial?.slug}
            required
            maxLength={120}
            pattern="[a-z0-9]+(-[a-z0-9]+)*"
            placeholder="adres-stati"
          />
        </label>
        <label>
          Редакционный код
          <input
            name="code"
            defaultValue={initial?.editorial_code}
            readOnly={!!initial}
            required
            maxLength={128}
          />
        </label>
        <label>
          Версия исходника
          <input
            name="sourceVersion"
            defaultValue={initial?.source_version ?? ''}
            required
          />
        </label>
        <label>
          Версия шаблона
          <input
            name="template"
            defaultValue={initial?.template_version ?? 'v1'}
            required
          />
        </label>
        {kind === 'article' && (
          <>
            <label>
              Раздел
              <select
                name="section"
                defaultValue={initial?.section || 'diseases'}
              >
                <option value="diseases">Заболевания</option>
                <option value="medications">Препараты</option>
                <option value="special_situations">Особые ситуации</option>
              </select>
            </label>
            <label>
              Тег заболевания
              <input
                name="tag"
                defaultValue={initial?.disease_tag}
                maxLength={128}
              />
            </label>
          </>
        )}
      </fieldset>
      <fieldset className="work-stack">
        <legend>Источники</legend>
        {sources.map((s, i) => (
          <div className="work-form-grid work-list__row" key={s.key}>
            <label>
              Название {i + 1}
              <input name={`title-${s.key}`} required defaultValue={s.title} />
            </label>
            <label>
              URL {i + 1}
              <input
                name={`url-${s.key}`}
                inputMode="url"
                placeholder="example.org"
                required
                defaultValue={s.url}
                onInput={(event) => event.currentTarget.setCustomValidity('')}
              />
            </label>
            <button
              className="work-quiet-button"
              type="button"
              onClick={() => {
                setEdited(true)
                setSources(sources.filter((x) => x.key !== s.key))
              }}
            >
              Убрать источник {i + 1}
            </button>
          </div>
        ))}
        <button
          className="work-quiet-button"
          type="button"
          disabled={sources.length >= 100}
          onClick={() => {
            setEdited(true)
            setSources([
              ...sources,
              { key: (sources.at(-1)?.key ?? -1) + 1, title: '', url: '' },
            ])
          }}
        >
          Добавить источник
        </button>
      </fieldset>
      {initial && (
        <p>
          Сохранение создаст черновик. Если материал опубликован, он исчезнет из
          библиотеки до новой проверки.
        </p>
      )}
      <footer className="work-actions editorial-form__actions">
        <button>Сохранить черновик</button>
        {submitForReview && (
          <button
            type="button"
            className="work-quiet-button"
            disabled={edited}
            onClick={submitForReview}
          >
            На рецензирование
          </button>
        )}
      </footer>
    </form>
  )
}
