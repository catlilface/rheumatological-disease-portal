import './theme-switch.css'
import { useId } from 'react'
import { t } from '@shared/i18n'
import { themes, type Theme } from '../model/theme'

type ThemeSwitchProps = {
  theme: Theme
  canChange: boolean
  onChange: (theme: Theme) => void
}

export default function ThemeSwitch({
  theme,
  canChange,
  onChange,
}: ThemeSwitchProps) {
  const groupName = useId()
  const unavailableId = `${groupName}-unavailable`

  return (
    <fieldset
      className="theme-switch"
      disabled={!canChange}
      aria-describedby={canChange ? undefined : unavailableId}
    >
      <legend>{t('theme.label')}</legend>
      <div className="theme-switch__options">
        {themes.map((option) => (
          <label className="theme-switch__option" key={option}>
            <input
              className="theme-switch__input"
              type="radio"
              name={groupName}
              value={option}
              checked={theme === option}
              onChange={() => onChange(option)}
            />
            <span className="theme-switch__symbol" title={t(`theme.${option}`)}>
              <span className="theme-switch__label">
                {t(`theme.${option}`)}
              </span>
              <svg
                width="17"
                height="17"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                {option === 'light' ? (
                  <>
                    <circle cx="12" cy="12" r="4" />
                    <path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42m0-14.14-1.42 1.42m-11.3 11.3-1.42 1.42" />
                  </>
                ) : (
                  <path d="M20.9 13.35A9 9 0 0 1 10.65 3.1a9 9 0 1 0 10.25 10.25Z" />
                )}
              </svg>
            </span>
          </label>
        ))}
      </div>
      {!canChange && (
        <p className="theme-switch__notice" id={unavailableId}>
          {t('theme.unavailable')}
        </p>
      )}
    </fieldset>
  )
}
