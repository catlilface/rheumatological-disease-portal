import { createContext, useContext } from 'react'
import type { SiteCatalog } from './api/contracts'
import { t } from './i18n'

export const operatorFields = [
  'fullName',
  'shortName',
  'taxId',
  'registrationId',
  'address',
  'postalAddress',
  'domain',
  'email',
  'privacyEmail',
  'phone',
] as const
export const fileFields = [
  'logo',
  'personal-info',
  'user-agreement',
  'medical-advices',
  'ai',
  'account-deletion',
  'cookies',
] as const
export type SiteField =
  'title' | (typeof operatorFields)[number] | (typeof fileFields)[number]
export function fieldLabel(field: SiteField) {
  if (field === 'title') return 'Название сайта'
  if (field === 'logo') return 'Логотип (PNG)'
  for (const name of operatorFields)
    if (field === name) return t(`about.details.${name}`)
  for (const slug of fileFields)
    if (field === slug) return t(`policy.${slug}.title`)
  return field
}
export function defaultText(field: SiteField) {
  if (field === 'title') return t('portal.title')
  for (const name of operatorFields)
    if (field === name) return t(`about.details.${name}Value`)
  return ''
}
export const SiteContext = createContext<{
  settings: SiteCatalog
  ready: boolean
  failed: boolean
  reload: () => void
}>({ settings: {}, ready: false, failed: false, reload: () => {} })
export const useSite = () => useContext(SiteContext)
export const siteAsset = (id: string) =>
  `/api/v1/site/files/${encodeURIComponent(id)}`
