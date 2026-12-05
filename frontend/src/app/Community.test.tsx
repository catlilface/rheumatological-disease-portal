import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { t } from '@shared/i18n'

afterEach(() => vi.unstubAllGlobals())
function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}
it.each(['patient', 'editor'])(
  'does not request the moderation queue as %s',
  async (role) => {
    const paths: string[] = []
    vi.stubGlobal('fetch', async (path: string) => {
      paths.push(path)
      return Response.json({
        kind: role === 'patient' ? 'member' : 'staff',
        roles: [role],
        session_id: 's',
      })
    })
    open('/moderation')
    expect(await screen.findByText(t('community.adminOnly'))).toBeVisible()
    expect(paths).not.toContain('/api/v1/moderation/cases?offset=0')
  },
)
it.each(['', 'Test reason'])(
  'submits a decision with reason "%s" for the displayed case version and session',
  async (reason) => {
    let decision: RequestInit | undefined
    vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
      if (path.endsWith('/auth/session'))
        return Response.json({
          kind: 'staff',
          roles: ['admin'],
          session_id: 'my-session',
        })
      if (path.includes('/moderation/cases?'))
        return Response.json({
          items: decision
            ? []
            : [
                {
                  case_id: 'c1',
                  version: 1,
                  body: 'Pending text',
                  kind: 'submission',
                },
              ],
          limit: 20,
          total: decision ? 0 : 1,
          offset: 0,
        })
      if (path.endsWith('/cases/c1/decision')) {
        decision = init
        return Response.json(
          { operation_id: 'op', status_url: '/api/v1/operations/community/op' },
          { status: 202 },
        )
      }
      if (path.endsWith('/operations/community/op'))
        return Response.json({
          operation_id: 'op',
          state: 'succeeded',
          resources: [],
        })
      throw new Error('Unexpected request')
    })
    open('/moderation')
    expect(await screen.findByText('Pending text')).toBeVisible()
    expect(
      screen.queryByRole('option', { name: t('community.hide') }),
    ).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(t('community.action')), {
      target: { value: 'reject' },
    })
    const field = screen.getByLabelText(/Причина/)
    expect(field).not.toBeRequired()
    fireEvent.change(field, { target: { value: reason } })
    fireEvent.click(screen.getByRole('button', { name: t('community.send') }))
    expect(await screen.findByText(t('community.empty'))).toBeVisible()
    expect(decision?.method).toBe('PUT')
    expect(new Headers(decision?.headers).get('X-Portal-Session')).toBe(
      'my-session',
    )
    expect(JSON.parse(String(decision?.body))).toEqual({
      action: 'reject',
      reason,
      expected_version: 1,
    })
  },
)
