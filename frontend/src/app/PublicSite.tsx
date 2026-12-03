import { useEffect, type ReactNode } from 'react'
import { bff } from '@shared/api/client'
import { useBffQuery } from '@shared/api/useBff'
import { SiteContext, siteAsset } from '@shared/siteSettings'

export function PublicSite({ children }: { children: ReactNode }) {
  const { state, reload } = useBffQuery(bff.site)
  const settings = state.status === 'success' ? state.data : {}
  const logo = settings.logo?.id
  useEffect(() => {
    const icon = document.querySelector<HTMLLinkElement>('link[rel=icon]')
    if (icon) {
      icon.href = logo ? siteAsset(logo) : '/favicon.svg'
      icon.type = logo ? 'image/png' : 'image/svg+xml'
    }
  }, [logo])
  return (
    <SiteContext.Provider
      value={{
        settings,
        ready: state.status === 'success',
        failed: state.status === 'error',
        reload,
      }}
    >
      {children}
    </SiteContext.Provider>
  )
}
