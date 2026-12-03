import './header.css'
import {
  Component,
  lazy,
  Suspense,
  useEffect,
  useRef,
  type ReactNode,
} from 'react'
import { Link, NavLink } from 'react-router'
import { t } from '@shared/i18n'
import { useSite, siteAsset } from '@shared/siteSettings'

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

export default function SiteHeader() {
  const headerRef = useRef<HTMLElement>(null)
  const { settings } = useSite()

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
    return () => window.removeEventListener('scroll', syncScrolled)
  }, [])

  return (
    <header className="header" ref={headerRef}>
      <div className="container header__inner">
        <Link className="brand" to="/">
          <img
            src={settings.logo ? siteAsset(settings.logo.id) : '/favicon.svg'}
            width={32}
            height={32}
            alt=""
          />
          {settings.title?.value ?? t('portal.title')}
        </Link>
        <nav className="header__nav" aria-label={t('nav.primary')}>
          <NavigationGlassBoundary>
            <Suspense fallback={null}>
              <NavigationGlass />
            </Suspense>
          </NavigationGlassBoundary>
          <NavLink to="/screening" caseSensitive>
            {t('nav.screening')}
          </NavLink>
          <NavLink to="/library" caseSensitive>
            {t('nav.library')}
          </NavLink>
          <NavLink to="/community" caseSensitive>
            {t('nav.community')}
          </NavLink>
          <NavLink to="/doctor" end caseSensitive>
            {t('nav.doctor')}
          </NavLink>
          <NavLink
            className="header__nav-info"
            to="/documents"
            end
            caseSensitive
          >
            {t('nav.documents')}
          </NavLink>
          <NavLink className="header__nav-info" to="/about" end caseSensitive>
            {t('nav.about')}
          </NavLink>
        </nav>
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
    </header>
  )
}
