import { bff } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { ReviewedMaterial } from '@shared/ui/ReviewedMaterial'
import { t } from '@shared/i18n'
import { LoadingState } from '@shared/ui/Workspace'

export function DoctorPage() {
  const { state, reload } = useBffQuery(bff.doctorRoute)
  return (
    <article className="article portal-flow work-read-region">
      {state.status === 'success' ? (
        <div className="portal-flow" data-reveal>
          <ReviewedMaterial material={state.data} />
        </div>
      ) : (
        <>
          <h1>{t('nav.doctor')}</h1>
          {state.status === 'loading' ? (
            <LoadingState />
          ) : (
            <RequestStatus {...state} onRetry={reload} />
          )}
        </>
      )}
    </article>
  )
}
