import type { Material } from '@shared/api/contracts'
import { t } from '@shared/i18n'
import './reader.css'

function sourceUrl(url: string) {
  try {
    const parsed = new URL(url)
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:')
      return parsed.href
  } catch {
    return undefined
  }
}

export function ReviewedMaterial({
  material,
  summary,
}: {
  material: Material
  summary?: string
}) {
  return (
    <>
      <header className="reader-heading">
        <h1>{material.title}</h1>
        {summary && <p className="reader-summary">{summary}</p>}
        <p className="article__meta">
          {t('library.reviewer', { name: material.reviewer.display_name })}
        </p>
      </header>
      <div className="reader-layout">
        <div className="reader-body">
          {material.body_markdown
            .trim()
            .split(/\r?\n[\t ]*\r?\n/)
            .map((paragraph, index) => (
              <p key={index}>{paragraph}</p>
            ))}
        </div>
        <aside className="reader-sources" aria-label={t('library.sources')}>
          <h2>{t('library.sources')}</h2>
          <ul>
            {material.sources.map(({ url, title }, index) => {
              const href = sourceUrl(url)
              return (
                <li key={index}>
                  {href ? (
                    <a href={href} rel="noreferrer">
                      {title}
                    </a>
                  ) : (
                    title
                  )}
                </li>
              )
            })}
          </ul>
        </aside>
      </div>
    </>
  )
}
