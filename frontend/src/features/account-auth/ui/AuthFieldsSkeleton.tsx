import { t } from '@shared/i18n'
import { Skeleton } from '@shared/ui/Skeleton'

export function AuthFieldsSkeleton({
  registration = false,
}: {
  registration?: boolean
}) {
  const fields = registration
    ? ['email', 'password', 'confirmation']
    : ['email', 'password']

  return (
    <>
      <p className="account-auth__sr-only" role="status">
        {t('api.loading')}
      </p>
      <div className="account-auth__skeleton" aria-hidden="true">
        {fields.map((field) => (
          <div className="account-auth__field" key={field}>
            <Skeleton className="account-auth__placeholder--label" />
            <Skeleton className="account-auth__placeholder--input" />
          </div>
        ))}
        {registration && (
          <>
            <Skeleton className="account-auth__placeholder--hint" />
            <Skeleton className="account-auth__placeholder--policy" />
          </>
        )}
        <Skeleton className="account-auth__placeholder--button" />
      </div>
    </>
  )
}
