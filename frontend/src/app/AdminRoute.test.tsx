import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import App from './App'
import { validateAdminPath } from '@shared/adminPath'

afterEach(() => {
  document.querySelector('meta[name=portal-admin-path]')?.remove()
  vi.unstubAllGlobals()
})
function open(path: string, role: string, custom?: string) {
  if (custom) {
    const meta = document.createElement('meta')
    meta.name = 'portal-admin-path'
    meta.content = custom
    document.head.append(meta)
  }
  const calls: string[] = []
  vi.stubGlobal('fetch', async (url: string) => {
    calls.push(url)
    return Response.json(
      url.endsWith('/auth/session')
        ? {
            kind: role === 'patient' ? 'member' : 'staff',
            roles: [role],
            session_id: 's',
          }
        : { items: [], total: 0 },
    )
  })
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
  return calls
}
it.each([
  ['/admin', undefined],
  ['/staff/console', '/staff/console'],
])('mounts administrator tools at %s', async (path, custom) => {
  open(path!, 'admin', custom)
  expect(
    await screen.findByRole('heading', { name: 'Администрирование' }),
  ).toBeInTheDocument()
  expect(
    await screen.findByRole('heading', { name: 'Публикация анкеты' }),
  ).toBeInTheDocument()
})
it('does not leave an alias at /admin when the route changes', async () => {
  const calls = open('/admin', 'admin', '/staff/console')
  expect(
    screen.queryByRole('heading', { name: 'Администрирование' }),
  ).toBeNull()
  expect(calls).not.toContain('/api/v1/auth/session')
})
it.each([
  '/',
  '/api/v1/admin',
  '/cabinet/staff',
  'https://admin.example',
  '/staff/:user',
  '/staff//admin',
  '/staff/',
  '/' + 'a'.repeat(200),
])('rejects conflicting or invalid paths: %s', (path) => {
  expect(() => validateAdminPath(path)).toThrow('PORTAL_ADMIN_PATH')
})
it.each(['patient', 'editor'])(
  'does not request admin data for %s',
  async (role) => {
    const calls = open('/admin', role)
    expect(
      await screen.findByText('Доступ только для администратора.'),
    ).toBeInTheDocument()
    expect(calls.filter((p) => p !== '/api/v1/auth/session')).toEqual([])
  },
)
