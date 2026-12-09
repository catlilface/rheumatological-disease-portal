import './header.css'
import {
  Component,
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  type FocusEvent,
  type ReactNode,
} from 'react'
import { Link, NavLink } from 'react-router'
import { t } from '@shared/i18n'
import { useSite, siteAsset } from '@shared/siteSettings'
import { ThemeSwitch, type Theme } from '@features'

const NavigationGlass = lazy(() => import('./NavigationGlass'))

class NavigationGlassBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    return this.state.failed ? null : this.props.children
  }
}

/** How long the lens stays after the page stops scrolling. */
const lensLinger = 400

/**
 * The liquid glass lens redraws an SVG displacement filter on every frame
 * that anything near it moves, so it is only mounted while it can be seen
 * doing something: while the page scrolls under it, and while the pointer or
 * keyboard focus is in the header. The rest of the time the controls keep
 * their plain frosted glass.
 */
function useLensActive() {
  const [scrolling, setScrolling] = useState(false)
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const scrolled = () => {
      setScrolling(true)
      clearTimeout(timer)
      timer = setTimeout(() => setScrolling(false), lensLinger)
    }
    window.addEventListener('scroll', scrolled, { passive: true })
    return () => {
      clearTimeout(timer)
      window.removeEventListener('scroll', scrolled)
    }
  }, [])

  return {
    active: scrolling || hovered || focused,
    handlers: {
      onPointerEnter: () => setHovered(true),
      onPointerLeave: () => setHovered(false),
      onFocus: () => setFocused(true),
      onBlur: (event: FocusEvent) => {
        if (!event.currentTarget.contains(event.relatedTarget))
          setFocused(false)
      },
    },
  }
}

export default function SiteHeader({
  theme,
  canChangeTheme,
  onChangeTheme,
}: {
  theme: Theme
  canChangeTheme: boolean
  onChangeTheme: (theme: Theme) => void
}) {
  const headerRef = useRef<HTMLElement>(null)
  const sections = useRef<HTMLDetailsElement>(null)
  const { settings } = useSite()
  const lens = useLensActive()

  useEffect(() => {
    const header = headerRef.current
    if (!header) return

    const syncScrolled = () => {
      const scrolled = window.scrollY > 24
      if (header.hasAttribute('data-scrolled') !== scrolled) {
        header.toggleAttribute('data-scrolled', scrolled)
      }
    }

    syncScrolled()
    window.addEventListener('scroll', syncScrolled, { passive: true })

    // Sticky page columns sit below the real header height at every width.
    const root = document.documentElement
    const syncOffset = () =>
      root.style.setProperty('--header-offset', header.offsetHeight + 'px')
    syncOffset()
    const resize =
      typeof ResizeObserver === 'undefined'
        ? undefined
        : new ResizeObserver(syncOffset)
    resize?.observe(header)

    return () => {
      window.removeEventListener('scroll', syncScrolled)
      resize?.disconnect()
    }
  }, [])

  useEffect(() => {
    function dismiss(event: PointerEvent) {
      const menu = sections.current
      if (
        menu?.open &&
        event.target instanceof Node &&
        !menu.contains(event.target)
      )
        menu.open = false
    }

    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [])

  const closeSections = () => {
    if (sections.current) sections.current.open = false
  }

  return (
    <header className="header" ref={headerRef} {...lens.handlers}>
      <div className="container header__inner">
        <Link className="brand" to="/">
          <img
            src={settings.logo ? siteAsset(settings.logo.id) : '/favicon.svg'}
            width={32}
            height={32}
            alt=""
          />
          <span>{settings.title?.value ?? t('portal.title')}</span>
        </Link>
        <div className="header__tools">
          {lens.active && (
            <NavigationGlassBoundary>
              <Suspense fallback={null}>
                <NavigationGlass dark={theme === 'dark'} />
              </Suspense>
            </NavigationGlassBoundary>
          )}
          <details
            ref={sections}
            className="header__sections"
            onBlur={(event) => {
              if (
                event.relatedTarget &&
                !event.currentTarget.contains(event.relatedTarget)
              )
                closeSections()
            }}
            onKeyDown={(event) => {
              if (event.key !== 'Escape' || !sections.current?.open) return
              event.preventDefault()
              event.stopPropagation()
              event.currentTarget.querySelector('summary')?.focus()
              closeSections()
            }}
          >
            <summary aria-label={t('nav.sections')}>
              <svg
                width="19"
                height="19"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.65"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <path d="M4 6h16M4 12h16M4 18h16" />
              </svg>
              <span>{t('nav.sections')}</span>
            </summary>
            <nav className="header__nav" aria-label={t('nav.primary')}>
              <NavLink to="/screening" caseSensitive onClick={closeSections}>
                {t('nav.screening')}
              </NavLink>
              <NavLink to="/library" caseSensitive onClick={closeSections}>
                {t('nav.library')}
              </NavLink>
              <NavLink to="/community" caseSensitive onClick={closeSections}>
                {t('nav.community')}
              </NavLink>
              <NavLink to="/doctor" end caseSensitive onClick={closeSections}>
                {t('nav.doctor')}
              </NavLink>
            </nav>
          </details>
          <ThemeSwitch
            theme={theme}
            canChange={canChangeTheme}
            onChange={onChangeTheme}
          />
          <NavLink
            className="header__account"
            to="/cabinet"
            end
            caseSensitive
            aria-label={t('nav.cabinet')}
          >
            {t('nav.account')}
          </NavLink>
        </div>
      </div>
    </header>
  )
}
