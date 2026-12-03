import { useEffect, type ReactNode } from 'react'
import { Route, Routes } from 'react-router'

import {
  AboutPage,
  CabinetPage,
  ArticlePage,
  DoctorPage,
  DocumentsPage,
  HomePage,
  LibraryPage,
  NotFoundPage,
  ResultPage,
  ScreeningPage,
  ScreeningSessionPage,
} from '@pages'
import { useSite } from '@shared/siteSettings'
import { adminPath } from '@shared/adminRoute'
import { AdminPage } from '../pages/cabinet/CabinetPage'
import { CommunityPage } from '../pages/community/CommunityPage'
import { ReportPage, SharedReport } from '../features/reports/Reports'
import { SiteFooter, SiteHeader } from '@widgets'
import { t, type MessageKey } from '@shared/i18n'

function PageContent({
  title,
  children,
}: {
  title?: MessageKey
  children: ReactNode
}) {
  const portal = useSite().settings.title?.value ?? t('portal.title')
  useEffect(() => {
    document.title = title
      ? t('portal.pageTitle', { page: t(title), portal })
      : portal
  }, [title, portal])

  return children
}

export default function App() {
  return (
    <div className="page">
      <div className="page-backdrop" aria-hidden="true" />
      <SiteHeader />
      <main className="container main">
        <Routes>
          <Route
            path={adminPath()}
            caseSensitive
            element={
              <PageContent title="nav.admin">
                <AdminPage />
              </PageContent>
            }
          />
          <Route
            path="reports/:id"
            element={
              <PageContent>
                <ReportPage />
              </PageContent>
            }
          />
          <Route
            path="reports/:id/shares/:share"
            element={
              <PageContent>
                <ReportPage />
              </PageContent>
            }
          />
          <Route
            path="shared-report"
            element={
              <PageContent>
                <SharedReport />
              </PageContent>
            }
          />
          <Route
            index
            element={
              <PageContent>
                <HomePage />
              </PageContent>
            }
          />
          <Route
            path="cabinet"
            caseSensitive
            element={
              <PageContent title="nav.cabinet">
                <CabinetPage />
              </PageContent>
            }
          />
          <Route
            path="community/:topic?"
            caseSensitive
            element={
              <PageContent title="nav.community">
                <CommunityPage />
              </PageContent>
            }
          />
          <Route
            path="moderation"
            caseSensitive
            element={
              <PageContent title="community.queue">
                <CommunityPage moderation />
              </PageContent>
            }
          />
          <Route
            path="about"
            caseSensitive
            element={
              <PageContent title="nav.about">
                <AboutPage />
              </PageContent>
            }
          />
          <Route
            path="documents"
            caseSensitive
            element={
              <PageContent title="documents.title">
                <DocumentsPage />
              </PageContent>
            }
          />
          <Route
            path="screening"
            caseSensitive
            element={
              <PageContent title="nav.screening">
                <ScreeningPage />
              </PageContent>
            }
          />
          <Route
            path="screening/:screeningId"
            caseSensitive
            element={
              <PageContent title="nav.screening">
                <ScreeningSessionPage />
              </PageContent>
            }
          />
          <Route
            path="results/:resultId/versions/:version"
            caseSensitive
            element={
              <PageContent title="result.title">
                <ResultPage />
              </PageContent>
            }
          />
          <Route
            path="library"
            caseSensitive
            element={
              <PageContent title="nav.library">
                <LibraryPage />
              </PageContent>
            }
          />
          <Route
            path="library/:slug"
            caseSensitive
            element={
              <PageContent title="nav.library">
                <ArticlePage />
              </PageContent>
            }
          />
          <Route
            path="doctor"
            caseSensitive
            element={
              <PageContent title="nav.doctor">
                <DoctorPage />
              </PageContent>
            }
          />
          <Route
            path="*"
            element={
              <PageContent title="notFound.title">
                <NotFoundPage />
              </PageContent>
            }
          />
        </Routes>
      </main>
      <SiteFooter />
    </div>
  )
}
