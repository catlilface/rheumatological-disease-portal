import './cabinet.css'
import { useSearchParams } from 'react-router'
import { adminPath } from '@shared/adminRoute'
import { AccountDirectory } from './AccountDirectory'
import { AiSettingsPanel } from './AiSettingsPanel'
import { SiteSettings } from './SiteSettings'
import { SurveyPublication } from './SurveyPublication'
import { useState, type ReactNode } from 'react'
import { AccountAuth, AccountAuthSkeleton } from '@features'
import { bff, BffError } from '@shared/api/client'
import type { Principal } from '@shared/api/contracts'
import { useBffCommand, useBffQuery } from '@shared/api/useBff'
import { usePortalPrincipal } from '@shared/api/usePortalPrincipal'
import { RequestStatus } from '@shared/ui/RequestStatus'
import { t } from '@shared/i18n'
import { CreateReport } from '../../features/reports/Reports'
import { PatientData } from './PatientData'
import { EditorialDesk, NewMaterial } from './EditorialDesk'
import { ContextLink, PageHeading, SectionNav } from '@shared/ui/Workspace'
import { ActionMenu } from '@shared/ui/ActionMenu'
import { PublicationRestrictionNotice } from '../../features/community/PublicationRestriction'
import { Moderation } from '../community/CommunityPage'

function MedicalConsent({ session }: { session: string }) {
  const policy = useBffQuery(bff.medicalDataPolicy)
  const action = useBffCommand<void>()
  const [policyChanged, setPolicyChanged] = useState(false)

  async function submit(version: string) {
    let stale = false
    await action.run(async (signal) => {
      try {
        await bff.acceptMedicalConsent(session, version, signal)
      } catch (error) {
        if (
          !(error instanceof BffError) ||
          error.code !== 'CONSENT_VERSION_MISMATCH'
        )
          throw error
        if (signal.aborted) return
        stale = true
        setPolicyChanged(true)
        policy.reload()
      }
    }, false)
    if (stale) action.reset()
  }

  return (
    <>
      <h2>{t('cabinet.medicalConsent')}</h2>
      <p>{t('cabinet.consentRequired')}</p>
      {policyChanged && <p role="status">{t('auth.consentChanged')}</p>}
      {policy.state.status === 'success' ? (
        <form
          className="portal-flow"
          onSubmit={(event) => {
            event.preventDefault()
            if (policy.state.status === 'success') {
              void submit(policy.state.data.version)
            }
          }}
        >
          <p>{policy.state.data.text}</p>
          <a href={policy.state.data.document_url}>
            {t('cabinet.consentDocument')}
          </a>
          <label>
            <input type="checkbox" required /> {t('cabinet.acceptConsent')}
          </label>
          <button disabled={action.busy}>{t('cabinet.saveConsent')}</button>
        </form>
      ) : (
        <RequestStatus {...policy.state} onRetry={policy.reload} />
      )}
      <RequestStatus {...action.state} />
    </>
  )
}

function needsAuthentication(
  state: ReturnType<typeof usePortalPrincipal>['state'],
) {
  if (state.status === 'success') return state.data.kind === 'guest'
  return (
    state.status === 'error' &&
    state.error instanceof BffError &&
    state.error.code === 'SESSION_REQUIRED'
  )
}

function CabinetFrame({
  children,
  headerAction,
  workspaceTitle,
}: {
  children: ReactNode
  headerAction?: ReactNode
  workspaceTitle?: string
}) {
  if (workspaceTitle) {
    return (
      <section className="work-page portal-flow">
        <PageHeading title={workspaceTitle} actions={headerAction} />
        {children}
      </section>
    )
  }
  return (
    <section className="article portal-flow cabinet-page">
      <div className="cabinet-header">
        <h1>{t('nav.cabinet')}</h1>
        {headerAction && <div className="cabinet-toolbar">{headerAction}</div>}
      </div>
      {children}
    </section>
  )
}

function AccountMenu({ session }: { session: string }) {
  const action = useBffCommand<void>()
  return (
    <>
      <ActionMenu
        label="Меню аккаунта"
        triggerText="Аккаунт"
        items={
          action.busy
            ? []
            : [
                {
                  label: t('cabinet.logout'),
                  danger: true,
                  opensDialog: false,
                  select: () =>
                    void action.run((signal) => bff.signOut(session, signal)),
                },
              ]
        }
      />
      <RequestStatus {...action.state} />
    </>
  )
}

function RoleForm({ session }: { session: string }) {
  const action = useBffCommand<void>()
  return (
    <form
      className="work-panel admin-role-form"
      aria-labelledby="roles-title"
      onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        void action.run(
          (signal) =>
            bff.setRole(
              session,
              String(data.get('email')),
              String(data.get('role')),
              signal,
            ),
          false,
        )
      }}
    >
      <h2 id="roles-title">Управление ролями</h2>
      <label>
        Email пользователя
        <input name="email" type="email" maxLength={254} required />
      </label>
      <label>
        Новая роль
        <select name="role" required defaultValue="">
          <option value="" disabled>
            Выберите роль
          </option>
          <option value="patient">Пациент</option>
          <option value="editor">Редактор</option>
          <option value="admin">Администратор</option>
        </select>
      </label>
      <p>После назначения пользователю потребуется войти заново.</p>
      <button disabled={action.busy}>Назначить роль</button>
      <RequestStatus {...action.state} />
      {action.state.status === 'success' && (
        <p role="status">Роль назначена.</p>
      )}
    </form>
  )
}

function SignedInCabinet({
  principal,
  revalidate,
  createMaterial,
}: {
  principal: Principal
  revalidate: ReturnType<typeof usePortalPrincipal>['revalidate']
  createMaterial: boolean
}) {
  const editor = principal.roles.includes('editor')
  const restricted = principal.publication_restriction?.active
  return (
    <CabinetFrame
      workspaceTitle={
        createMaterial
          ? t('editorial.new')
          : editor
            ? 'Кабинет редактора'
            : undefined
      }
      headerAction={<AccountMenu session={principal.session_id} />}
    >
      {principal.publication_restriction?.active && (
        <PublicationRestrictionNotice
          restriction={principal.publication_restriction}
        />
      )}
      {createMaterial ? (
        editor && !restricted ? (
          <NewMaterial session={principal.session_id} revalidate={revalidate} />
        ) : (
          <div className="work-panel">
            {!editor && <p>Создавать статьи могут редакторы.</p>}
            <ContextLink to="/cabinet">В личный кабинет</ContextLink>
          </div>
        )
      ) : principal.roles.includes('patient') &&
        !principal.has_medical_consent ? (
        <MedicalConsent session={principal.session_id} />
      ) : principal.roles.includes('patient') ? (
        <>
          <CreateReport session={principal.session_id} />
          <PatientData
            key={principal.session_id}
            session={principal.session_id}
          />
        </>
      ) : editor ? (
        <EditorialDesk
          role="editor"
          session={principal.session_id}
          restricted={restricted}
          revalidate={revalidate}
        />
      ) : (
        <p>{t('cabinet.patientOnly')}</p>
      )}
    </CabinetFrame>
  )
}

const adminSections = [
  { section: 'library', label: 'Библиотека' },
  { section: 'users', label: 'Пользователи и роли' },
  { section: 'survey', label: 'Анкета' },
  { section: 'site', label: 'Оформление сайта' },
  { section: 'ai', label: 'Настройки ИИ' },
  { section: 'moderation', label: 'Модерация сообщества' },
] as const

function AdminWorkspace({ session }: { session: string }) {
  const [params] = useSearchParams()
  const section =
    adminSections.find((item) => item.section === params.get('section'))
      ?.section ?? 'library'
  const rawOffset = Number(params.get('offset'))
  const offset =
    Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  return (
    <section className="work-page portal-flow admin-workspace">
      <aside className="admin-workspace__sidebar">
        <h1>{t('nav.admin')}</h1>
        <SectionNav
          label="Разделы администрирования"
          items={adminSections.map((item) => ({
            label: item.label,
            to:
              item.section === 'library'
                ? adminPath()
                : adminPath() + '?section=' + item.section,
            current: item.section === section,
          }))}
        />
        <AccountMenu session={session} />
      </aside>
      <div key={section} className="admin-workspace__content work-stack">
        {section === 'library' && (
          <EditorialDesk role="admin" session={session} />
        )}
        {section === 'users' && (
          <div className="admin-users">
            <AccountDirectory session={session} />
            <RoleForm session={session} />
          </div>
        )}
        {section === 'site' && <SiteSettings session={session} />}
        {section === 'ai' && <AiSettingsPanel session={session} />}
        {section === 'survey' && <SurveyPublication session={session} />}
        {section === 'moderation' && (
          <section className="work-panel">
            <h2>{t('community.queue')}</h2>
            <Moderation session={session} offset={offset} />
          </section>
        )}
      </div>
    </section>
  )
}

export function CabinetPage({
  createMaterial = false,
  administration = false,
}: {
  createMaterial?: boolean
  administration?: boolean
}) {
  const { state, reload, revalidate } = usePortalPrincipal()

  if (state.status === 'loading') return <AccountAuthSkeleton />
  if (needsAuthentication(state)) return <AccountAuth />
  if (state.status === 'success') {
    if (!createMaterial && state.data.roles.includes('admin'))
      return (
        <AdminWorkspace
          key={state.data.session_id}
          session={state.data.session_id}
        />
      )
    if (administration) return <p>Доступ только для администратора.</p>
    return (
      <SignedInCabinet
        key={state.data.session_id}
        principal={state.data}
        revalidate={revalidate}
        createMaterial={createMaterial}
      />
    )
  }

  return (
    <CabinetFrame>
      <RequestStatus {...state} onRetry={reload} />
    </CabinetFrame>
  )
}
