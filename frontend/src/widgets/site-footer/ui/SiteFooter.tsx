import './footer.css'
import { useRef, useState } from 'react'
import { NavLink } from 'react-router'
import { policyHref } from '@entities'
import { CookieNotice, type CookieConsent } from '@features'
import { t } from '@shared/i18n'

function MedicalDisclaimer() {
  return (
    <div>
      <h2>{t('policy.medical-advices.title')}</h2>
      <p>{t('disclaimer.summary')}</p>
      <a href={policyHref('medical-advices')}>{t('disclaimer.fullText')}</a>
    </div>
  )
}

export default function SiteFooter({
  consent,
  onSaveConsent,
}: {
  consent: CookieConsent | null
  onSaveConsent: (choice: CookieConsent) => void
}) {
  const [settingsOpen, setSettingsOpen] = useState(false)
  const cookieSettingsButton = useRef<HTMLButtonElement>(null)

  const openSettings = () => setSettingsOpen(true)
  const saveConsent = (choice: CookieConsent) => {
    onSaveConsent(choice)
    setSettingsOpen(false)
    cookieSettingsButton.current?.focus()
  }

  return (
    <>
      <footer className="footer">
        <div className="container footer__inner">
          <MedicalDisclaimer />
          <nav className="footer__nav" aria-label={t('nav.footer')}>
            <NavLink to="/documents" end>
              {t('documents.title')}
            </NavLink>
            <NavLink to="/about" end>
              {t('nav.about')}
            </NavLink>
            <button
              type="button"
              className="text-button"
              ref={cookieSettingsButton}
              onClick={openSettings}
            >
              {t('cookies.settings')}
            </button>
          </nav>
        </div>
      </footer>

      {(!consent || settingsOpen) && (
        <CookieNotice
          consent={consent}
          settingsOpen={settingsOpen}
          onOpenSettings={openSettings}
          onSave={saveConsent}
        />
      )}
    </>
  )
}
