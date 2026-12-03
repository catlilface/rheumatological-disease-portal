import { validateAdminPath } from './adminPath'
export function adminPath() {
  return validateAdminPath(
    document.querySelector<HTMLMetaElement>('meta[name="portal-admin-path"]')
      ?.content ?? '/admin',
  )
}
