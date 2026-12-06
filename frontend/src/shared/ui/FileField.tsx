import { useId, useRef, useState, type ComponentPropsWithoutRef } from 'react'

export function FileField({
  label,
  ...input
}: Omit<
  ComponentPropsWithoutRef<'input'>,
  'type' | 'value' | 'defaultValue' | 'onChange'
> & { label: string }) {
  const [filename, setFilename] = useState('')
  const generatedId = useId()
  const field = useRef<HTMLInputElement>(null)
  const id = input.id ?? generatedId
  return (
    <div className="work-file">
      <label htmlFor={id}>{label}</label>
      <div className="work-file__control">
        <div className="work-file__picker">
          <input
            {...input}
            id={id}
            ref={field}
            type="file"
            onChange={(event) =>
              setFilename(event.currentTarget.files?.[0]?.name ?? '')
            }
          />
          <span className="work-file__button" aria-hidden="true">
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="m8 13 6-6a3 3 0 0 1 4 4l-8 8a4.5 4.5 0 0 1-6-6l9-9a6 6 0 0 1 8 8l-8 8" />
            </svg>
            {filename ? 'Заменить файл' : 'Выбрать файл'}
          </span>
          <span className="work-file__name" aria-hidden="true" title={filename}>
            {filename || 'Файл не выбран'}
          </span>
        </div>
        {filename && (
          <button
            type="button"
            className="work-quiet-button work-file__clear"
            aria-label="Убрать выбранный файл"
            disabled={input.disabled}
            onClick={() => {
              const file = field.current
              if (!file) return
              file.value = ''
              file.focus()
              file.dispatchEvent(new Event('change', { bubbles: true }))
            }}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="m4 4 8 8m0-8-8 8" />
            </svg>
            Убрать
          </button>
        )}
      </div>
    </div>
  )
}
