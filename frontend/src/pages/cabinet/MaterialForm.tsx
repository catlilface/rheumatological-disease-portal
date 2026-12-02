import { useState, type FormEvent } from 'react'
import type { EditorialBody, MaterialRevision } from '@shared/api/contracts'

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
    const data = new FormData(e.currentTarget)
    const text = (field: string) => String(data.get(field) ?? '').trim()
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
      sources: sources.map(({ key }) => ({
        title: text(`title-${key}`),
        url: text(`url-${key}`),
      })),
    })
  }
  return (
    <form
      className="cabinet-form"
      aria-label="Текст материала"
      onSubmit={submit}
      onChange={() => setEdited(true)}
    >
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
      <label>
        Заголовок
        <input name="title" defaultValue={initial?.title} required />
      </label>
      <label>
        Краткое описание
        <textarea name="summary" defaultValue={initial?.summary} required />
      </label>
      <label>
        Текст (Markdown)
        <textarea
          name="body"
          rows={8}
          defaultValue={initial?.body_markdown}
          required
        />
      </label>
      <fieldset>
        <legend>Источники</legend>
        {sources.map((s, i) => (
          <div key={s.key}>
            <label>
              Название {i + 1}
              <input name={`title-${s.key}`} required defaultValue={s.title} />
            </label>
            <label>
              URL {i + 1}
              <input
                name={`url-${s.key}`}
                type="url"
                pattern="https?://.+"
                required
                defaultValue={s.url}
              />
            </label>
            <button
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
      <button>Сохранить черновик</button>
      {submitForReview && (
        <button type="button" disabled={edited} onClick={submitForReview}>
          На рецензирование
        </button>
      )}
    </form>
  )
}
