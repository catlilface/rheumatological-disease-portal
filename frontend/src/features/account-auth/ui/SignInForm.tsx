import type { FormEvent } from 'react'
import { bff } from '@shared/api/client'
import { t } from '@shared/i18n'
import {
  AuthRequestStatus,
  Credentials,
  type AuthAction,
} from './AuthFormParts'

export function SignInForm({ action }: { action: AuthAction }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    void action.run(
      (signal) =>
        bff.signIn(
          String(data.get('email')),
          String(data.get('password')),
          signal,
        ),
      false,
    )
  }

  return (
    <form className="account-auth__form" onSubmit={submit}>
      <fieldset disabled={action.busy} className="account-auth__fields">
        <legend className="account-auth__sr-only">{t('auth.signIn')}</legend>
        <Credentials />
        <button type="submit">{t('cabinet.login')}</button>
      </fieldset>
      <AuthRequestStatus action={action} />
    </form>
  )
}
