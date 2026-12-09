import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { t } from '@shared/i18n'
import App from './App'

function renderApp(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('App', () => {
  it.each(['/', '/documents', '/about', '/missing'])(
    'shows the medical disclaimer at %s',
    (path) => {
      renderApp(path)

      const footer = within(screen.getByRole('contentinfo'))
      expect(footer.getByText(t('disclaimer.summary'))).toBeInTheDocument()
      expect(
        footer.getByRole('link', { name: t('disclaimer.fullText') }),
      ).toHaveAttribute('href', '/api/v1/site/legal/medical-advices')
    },
  )

  it('lists all seven PDF policies and the operator page', () => {
    renderApp('/documents')

    const main = within(screen.getByRole('main'))
    expect(
      main.getAllByRole('link').map((link) => link.getAttribute('href')),
    ).toEqual([
      '/api/v1/site/legal/personal-info',
      '/api/v1/site/legal/personal-info-agreement',
      '/api/v1/site/legal/user-agreement',
      '/api/v1/site/legal/medical-advices',
      '/api/v1/site/legal/ai',
      '/api/v1/site/legal/account-deletion',
      '/api/v1/site/legal/cookies',
      '/about',
    ])
  })

  it('updates the page title and marks the current navigation link', () => {
    renderApp()
    const footer = within(screen.getByRole('contentinfo'))
    const link = footer.getByRole('link', { name: t('documents.title') })
    fireEvent.click(link)

    expect(link).toHaveAttribute('aria-current', 'page')
    expect(document.title).toBe(
      t('portal.pageTitle', {
        page: t('documents.title'),
        portal: t('portal.title'),
      }),
    )
  })

  it('rotates the home carousel until the user pauses or chooses a slide', () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    renderApp()

    const carousel = within(
      screen.getByRole('group', { name: t('home.illustrations') }),
    )
    const slide = (number: string) =>
      carousel.getByRole('button', { name: t('home.slide.choose', { number }) })
    const tick = () =>
      act(() => {
        vi.advanceTimersByTime(6500)
      })

    expect(slide('1')).toHaveAttribute('aria-current', 'true')
    tick()
    expect(slide('2')).toHaveAttribute('aria-current', 'true')

    fireEvent.click(
      carousel.getByRole('button', { name: t('home.slide.pause') }),
    )
    tick()
    expect(slide('2')).toHaveAttribute('aria-current', 'true')

    fireEvent.click(
      carousel.getByRole('button', { name: t('home.slide.play') }),
    )
    tick()
    expect(slide('3')).toHaveAttribute('aria-current', 'true')

    fireEvent.click(slide('1'))
    tick()
    expect(slide('1')).toHaveAttribute('aria-current', 'true')
  })

  describe('home carousel rests', () => {
    const carousel = () =>
      within(screen.getByRole('group', { name: t('home.illustrations') }))
    const current = () =>
      ['1', '2', '3'].findIndex(
        (number) =>
          carousel()
            .getByRole('button', { name: t('home.slide.choose', { number }) })
            .getAttribute('aria-current') === 'true',
      )
    const wait = (ms: number) =>
      act(() => {
        vi.advanceTimersByTime(ms)
      })
    const move = (x: number) =>
      act(() => {
        window.dispatchEvent(
          new MouseEvent('pointermove', { clientX: x, clientY: 10 }),
        )
      })

    it('after a while without input, and resumes on input', () => {
      vi.useFakeTimers()
      vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
      renderApp()

      // At 6.5 s the second slide shows; after 12 s of nobody it stays put.
      wait(13_000)
      expect(current()).toBe(1)
      wait(13_000)
      expect(current()).toBe(1)
      // The button still offers to pause: only the idle rest holds it.
      expect(
        carousel().getByRole('button', { name: t('home.slide.pause') }),
      ).toBeInTheDocument()

      move(40)
      wait(6_500)
      expect(current()).toBe(2)
    })

    it('while the tab is hidden', () => {
      vi.useFakeTimers()
      let hidden = false
      vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
      renderApp()

      hidden = true
      act(() => {
        document.dispatchEvent(new Event('visibilitychange'))
      })
      wait(20_000)
      expect(current()).toBe(0)
    })

    it('while it is scrolled out of view', () => {
      vi.useFakeTimers()
      vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
      let report: (entries: { isIntersecting: boolean }[]) => void = () => {}
      vi.stubGlobal(
        'IntersectionObserver',
        class {
          constructor(callback: typeof report) {
            report = callback
          }
          observe() {}
          disconnect() {}
        },
      )
      renderApp()

      act(() => report([{ isIntersecting: false }]))
      wait(6_500)
      expect(current()).toBe(0)

      act(() => report([{ isIntersecting: true }]))
      move(20)
      wait(6_500)
      expect(current()).toBe(1)
      vi.unstubAllGlobals()
    })
  })
})

describe('Cookie consent', () => {
  it.each([
    ['cookies.accept', true],
    ['cookies.reject', false],
  ] as const)('persists the choice made with "%s"', (action, value) => {
    const notice = () =>
      screen.queryByRole('region', { name: t('cookies.title') })
    const { unmount } = renderApp()

    expect(notice()).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: t(action) }))
    expect(localStorage.getItem('cookie-consent')).toBe(
      JSON.stringify({ functional: value, analytics: value }),
    )
    expect(notice()).not.toBeInTheDocument()

    unmount()
    renderApp()
    expect(notice()).not.toBeInTheDocument()
  })

  it('lets the user revise consent from the footer and restores focus after saving', () => {
    localStorage.setItem(
      'cookie-consent',
      JSON.stringify({ functional: true, analytics: true }),
    )
    renderApp()

    const settings = screen.getByRole('button', { name: t('cookies.settings') })
    fireEvent.click(settings)
    const group = screen.getByRole('group', { name: t('cookies.optional') })
    expect(group).toHaveFocus()
    const analytics = within(group).getByRole('checkbox', {
      name: t('cookies.analytics.label'),
    })
    expect(analytics).toHaveAccessibleDescription(
      t('cookies.analytics.description'),
    )
    expect(analytics).toBeChecked()
    fireEvent.click(analytics)
    fireEvent.click(
      within(group).getByRole('button', { name: t('cookies.save') }),
    )

    expect(localStorage.getItem('cookie-consent')).toBe(
      JSON.stringify({ functional: true, analytics: false }),
    )
    expect(settings).toHaveFocus()
  })
})

describe('Theme', () => {
  const themeGroup = () => screen.getByRole('group', { name: t('theme.label') })
  const themeOption = (option: 'light' | 'dark') =>
    within(themeGroup()).getByRole('radio', { name: t(`theme.${option}`) })

  it('switches between light and dark and persists the selection with functional consent', () => {
    const { unmount } = renderApp()
    expect(themeOption('light')).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('light')

    fireEvent.click(themeOption('dark'))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('portal-theme')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: t('cookies.accept') }))
    expect(localStorage.getItem('portal-theme')).toBe('dark')

    unmount()
    renderApp()
    expect(themeOption('dark')).toBeChecked()
    fireEvent.click(themeOption('light'))
    expect(localStorage.getItem('portal-theme')).toBe('light')
    expect(document.documentElement.dataset.theme).toBe('light')

    fireEvent.click(screen.getByRole('button', { name: t('cookies.settings') }))
    fireEvent.click(screen.getByRole('button', { name: t('cookies.reject') }))
    expect(localStorage.getItem('portal-theme')).toBeNull()
  })

  it('defaults to light for a saved legacy system theme', () => {
    localStorage.setItem(
      'cookie-consent',
      JSON.stringify({ functional: true, analytics: false }),
    )
    localStorage.setItem('portal-theme', 'auto')
    renderApp()

    expect(within(themeGroup()).getAllByRole('radio')).toHaveLength(2)
    expect(themeOption('light')).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('disables the theme selector if storage cannot be read', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage unavailable')
    })
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})

    renderApp()

    expect(warn).toHaveBeenCalled()
    expect(themeOption('dark')).toBeDisabled()
    expect(themeGroup()).toHaveAccessibleDescription(t('theme.unavailable'))
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('preserves the previously applied theme if writing the new choice fails', () => {
    localStorage.setItem(
      'cookie-consent',
      JSON.stringify({ functional: true, analytics: false }),
    )
    localStorage.setItem('portal-theme', 'light')
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    renderApp()

    const setItem = vi
      .spyOn(Storage.prototype, 'setItem')
      .mockImplementation(() => {
        throw new Error('Storage unavailable')
      })
    fireEvent.click(themeOption('dark'))

    expect(warn).toHaveBeenCalled()
    expect(themeOption('dark')).toBeDisabled()
    expect(themeOption('light')).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(localStorage.getItem('portal-theme')).toBe('light')

    setItem.mockRestore()
    fireEvent.click(screen.getByRole('button', { name: t('cookies.settings') }))
    fireEvent.click(screen.getByRole('button', { name: t('cookies.reject') }))
    expect(localStorage.getItem('portal-theme')).toBeNull()
    expect(themeOption('dark')).toBeDisabled()
  })
})
