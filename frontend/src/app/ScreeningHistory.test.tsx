import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { notifySessionChange } from '@shared/api/sessionChange'
import { t } from '@shared/i18n'
import { CabinetPage } from '../pages/cabinet/CabinetPage'
import { ScreeningPage } from '../pages/screening'

const path = '/api/v1/me/screening-results?limit=20&offset='
const survey = {
  survey_id: 'current',
  weights_version: 'v1',
  disclaimer_version: 'v1',
  disclaimer: 'Тестовая анкета.',
  confirmation_text: t('screening.confirmation'),
}
const first = '01980000-0000-7000-8000-000000000001'
const second = '01980000-0000-7000-8000-000000000002'
const resultPage = (id: string, version: number, total: number) =>
  Response.json({
    items: [{ result_id: id, version, scoring_complete: true, score: 0 }],
    total,
    limit: 20,
  })

afterEach(() => vi.unstubAllGlobals())

it.each([
  ['анкета', ScreeningPage, 'Прошлые результаты'],
  ['кабинет', CabinetPage, t('cabinet.history')],
] as const)(
  '%s: switches owners without retaining links, page offset or late responses',
  async (_, Page, title) => {
    let owner = 'alice'
    let finishOldPage!: (r: Response) => void
    let oldPageSignal: AbortSignal | undefined
    let pendingSession: Promise<Response> | undefined
    const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/v1/surveys/current') return Response.json(survey)
      if (url === '/api/v1/auth/session')
        return (
          pendingSession ??
          Response.json({
            kind: 'member',
            roles: ['patient'],
            session_id: owner,
            has_medical_consent: true,
          })
        )
      if (url.startsWith(path)) {
        expect(init?.credentials).toBe('include')
        expect(init?.cache).toBe('no-store')
        expect(new Headers(init?.headers).get('X-Portal-Session')).toBe(owner)
        if (url === path + '20' && owner === 'alice') {
          oldPageSignal = init?.signal ?? undefined
          return new Promise<Response>((resolve) => {
            finishOldPage = resolve
          })
        }
        if (url === path + '0')
          return owner === 'alice'
            ? resultPage(first, 2, 21)
            : resultPage(second, 1, 1)
      }
      return Response.json({}, { status: 404 })
    })
    vi.stubGlobal('fetch', fetcher)
    render(
      <MemoryRouter>
        <Page />
      </MemoryRouter>,
    )
    const section = () => within(screen.getByRole('region', { name: title }))
    await screen.findByRole('link', { name: 'Результат 1, версия 2' })
    expect(section().getByRole('link')).toHaveAttribute(
      'href',
      `/results/${first}/versions/2`,
    )
    if (Page === ScreeningPage) {
      expect(
        screen
          .getByRole('button', { name: t('screening.start') })
          .compareDocumentPosition(
            section().getByRole('heading', { name: title, level: 2 }),
          ) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
    }
    fireEvent.click(section().getByRole('button', { name: t('library.next') }))
    expect(oldPageSignal).toBeDefined()
    owner = 'bob'
    act(() => notifySessionChange())
    expect(oldPageSignal?.aborted).toBe(true)
    expect(
      screen.queryByRole('link', { name: 'Результат 1, версия 2' }),
    ).not.toBeInTheDocument()
    await screen.findByRole('link', { name: 'Результат 1, версия 1' })
    await act(async () => finishOldPage(resultPage(first, 3, 21)))
    expect(section().getAllByRole('link')).toHaveLength(1)
    expect(section().getByRole('link')).toHaveAttribute(
      'href',
      `/results/${second}/versions/1`,
    )
    expect(
      section().queryByRole('button', { name: t('library.previous') }),
    ).not.toBeInTheDocument()

    let finishSwitch!: (r: Response) => void
    pendingSession = new Promise((resolve) => {
      finishSwitch = resolve
    })
    act(() => notifySessionChange())
    expect(
      screen.queryByRole('link', { name: 'Результат 1, версия 1' }),
    ).not.toBeInTheDocument()
    await act(async () =>
      finishSwitch(
        Response.json({ kind: 'guest', roles: [], session_id: 'guest' }),
      ),
    )
    expect(
      screen.queryByRole('link', { name: 'Результат 1, версия 1' }),
    ).not.toBeInTheDocument()
  },
)

it.each([
  ['guest', [], false],
  ['member', ['patient'], false],
  ['staff', ['admin'], true],
] as const)(
  'screening does not request private history for %s without patient access (%j, %s)',
  async (kind, roles, consent) => {
    const fetcher = vi.fn(async (url: string) =>
      url === '/api/v1/auth/session'
        ? Response.json({
            kind,
            roles,
            has_medical_consent: consent,
            session_id: 'test',
          })
        : Response.json(survey),
    )
    vi.stubGlobal('fetch', fetcher)
    render(
      <MemoryRouter>
        <ScreeningPage />
      </MemoryRouter>,
    )
    const history = within(
      await screen.findByRole('region', { name: 'Прошлые результаты' }),
    )
    await history.findByText(/войдите|согласие|пациент/i)
    expect(fetcher.mock.calls.map(([url]) => url)).not.toContain(path + '0')
  },
)
