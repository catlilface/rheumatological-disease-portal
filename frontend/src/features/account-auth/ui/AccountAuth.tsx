import './account-auth.css'
import { useState, type PointerEvent, type ReactNode } from 'react'
import type { Principal } from '@shared/api/contracts'
import { useBffCommand } from '@shared/api/useBff'
import { t } from '@shared/i18n'
import { Skeleton } from '@shared/ui/Skeleton'
import { AuthFieldsSkeleton } from './AuthFieldsSkeleton'
import { Registration } from './Registration'
import { SignInForm } from './SignInForm'

function moveButtonShine(event: PointerEvent<HTMLDivElement>) {
  if (event.pointerType === 'touch' || !(event.target instanceof Element))
    return
  const button = event.target.closest('button:not(:disabled)')
  if (!(button instanceof HTMLButtonElement)) return

  const { left, top } = button.getBoundingClientRect()
  button.style.setProperty('--auth-shine-x', `${event.clientX - left}px`)
  button.style.setProperty('--auth-shine-y', `${event.clientY - top}px`)
}

function AuthPanel({ children }: { children: ReactNode }) {
  return (
    <section className="account-auth" aria-labelledby="account-auth-title">
      <span className="account-auth__backdrop" aria-hidden="true" />
      <div className="account-auth__panel" onPointerMove={moveButtonShine}>
        <h1 id="account-auth-title">{t('nav.cabinet')}</h1>
        {children}
      </div>
    </section>
  )
}

export function AccountAuthSkeleton() {
  return (
    <AuthPanel>
      <AuthFieldsSkeleton />
      <Skeleton className="account-auth__placeholder--button" />
    </AuthPanel>
  )
}

export function AccountAuth() {
  const [registration, setRegistration] = useState(false)
  const action = useBffCommand<Principal>()
  return (
    <AuthPanel>
      {registration ? (
        <Registration action={action} />
      ) : (
        <SignInForm action={action} />
      )}
      <button
        type="button"
        className="account-auth__mode"
        disabled={action.busy}
        onClick={() => {
          if (action.reset()) setRegistration((current) => !current)
        }}
      >
        {t(registration ? 'auth.backToSignIn' : 'auth.createAccount')}
      </button>
    </AuthPanel>
  )
}
