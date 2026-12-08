import './home.css'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Link } from 'react-router'
import { t } from '@shared/i18n'
import { useUserActive } from '@shared/ui/userActivity'

const sections = [
  { id: 'screening', path: '/screening' },
  { id: 'library', path: '/library' },
  { id: 'doctor', path: '/doctor' },
  { id: 'community', path: '/community' },
] as const

const illustrations = [
  {
    src: '/images/joint-hero.webp',
    darkSrc: '/images/joint-knee-dark.webp',
    alt: 'home.slide.knee',
  },
  { src: '/images/joint-wrist.webp', alt: 'home.slide.wrist' },
  { src: '/images/joint-shoulder.webp', alt: 'home.slide.shoulder' },
] as const

const slideDuration = 6500
const reducedMotion = '(prefers-reduced-motion: reduce)'

function HomeCarousel() {
  const [current, setCurrent] = useState(0)
  const [auto, setAuto] = useState(
    () => !window.matchMedia?.(reducedMotion).matches,
  )
  const [hovering, setHovering] = useState(false)
  const [visible, setVisible] = useState(() => !document.hidden)
  const [onscreen, setOnscreen] = useState(true)
  // Like the page backdrop, autoplay rests while nobody is using the page;
  // the play button keeps its state, only the slide and progress hold.
  const active = useUserActive()
  const root = useRef<HTMLDivElement>(null)
  const timing = useRef({ slide: 0, remaining: slideDuration })
  const playing = auto && !hovering && visible && active && onscreen

  useEffect(() => {
    const element = root.current
    if (!element || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(([entry]) =>
      setOnscreen(entry.isIntersecting),
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const preference = window.matchMedia?.(reducedMotion)
    const syncVisibility = () => setVisible(!document.hidden)
    const syncMotion = (event: MediaQueryListEvent) => {
      if (event.matches) setAuto(false)
    }
    document.addEventListener('visibilitychange', syncVisibility)
    preference?.addEventListener('change', syncMotion)
    return () => {
      document.removeEventListener('visibilitychange', syncVisibility)
      preference?.removeEventListener('change', syncMotion)
    }
  }, [])

  useEffect(() => {
    if (!auto || timing.current.slide !== current) {
      timing.current = { slide: current, remaining: slideDuration }
    }
    if (!playing) return
    const active = timing.current
    const started = performance.now()
    const timeout = window.setTimeout(
      () => setCurrent((index) => (index + 1) % illustrations.length),
      active.remaining,
    )
    return () => {
      window.clearTimeout(timeout)
      active.remaining = Math.max(
        0,
        active.remaining - (performance.now() - started),
      )
    }
  }, [auto, current, playing])

  function choose(index: number) {
    setAuto(false)
    setCurrent(index)
  }

  function step(direction: number) {
    setAuto(false)
    setCurrent(
      (index) =>
        (index + direction + illustrations.length) % illustrations.length,
    )
  }

  return (
    <div
      ref={root}
      className="hero-carousel"
      role="group"
      aria-label={t('home.illustrations')}
      data-auto={auto || undefined}
      data-playing={playing || undefined}
      style={{ '--slide-duration': `${slideDuration}ms` } as CSSProperties}
      onPointerEnter={(event) => {
        if (event.pointerType === 'mouse') setHovering(true)
      }}
      onPointerLeave={() => setHovering(false)}
    >
      <div className="hero-carousel__visual">
        {illustrations.map((slide, index) => (
          <div
            className="hero-carousel__slide"
            key={slide.src}
            role="img"
            aria-label={t(slide.alt)}
            aria-hidden={index !== current}
            data-current={index === current || undefined}
          >
            <img
              className={
                'darkSrc' in slide ? 'hero-carousel__light' : undefined
              }
              src={slide.src}
              alt=""
              fetchPriority={index === 0 ? 'high' : 'low'}
              decoding="async"
            />
            {'darkSrc' in slide && (
              <img
                className="hero-carousel__dark"
                src={slide.darkSrc}
                alt=""
                decoding="async"
              />
            )}
          </div>
        ))}
      </div>
      <div
        className="hero-carousel__controls"
        onFocus={(event) => {
          if (
            !event.currentTarget.contains(event.relatedTarget) &&
            event.target.matches(':focus-visible')
          )
            setAuto(false)
        }}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          step(event.key === 'ArrowLeft' ? -1 : 1)
        }}
      >
        <button
          type="button"
          className="hero-carousel__rotation"
          aria-label={t(auto ? 'home.slide.pause' : 'home.slide.play')}
          onClick={() => setAuto((value) => !value)}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            {auto ? <path d="M6 4v8m4-8v8" /> : <path d="m6 4 6 4-6 4z" />}
          </svg>
        </button>
        <div className="hero-carousel__tracks">
          {illustrations.map(({ src }, index) => (
            <button
              type="button"
              className="hero-carousel__track"
              key={src}
              aria-label={t('home.slide.choose', { number: String(index + 1) })}
              aria-current={index === current ? 'true' : undefined}
              onClick={() => choose(index)}
            >
              <span aria-hidden="true" />
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-label={t('home.slide.previous')}
          onClick={() => step(-1)}
        >
          <svg
            width="17"
            height="17"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="m10 4-4 4 4 4" />
          </svg>
        </button>
        <button
          type="button"
          aria-label={t('home.slide.next')}
          onClick={() => step(1)}
        >
          <svg
            width="17"
            height="17"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="m6 4 4 4-4 4" />
          </svg>
        </button>
      </div>
      <span
        className="hero-carousel__announcement"
        aria-live={auto ? 'off' : 'polite'}
      >
        {t(illustrations[current].alt)}
      </span>
    </div>
  )
}

function HomeSections() {
  return (
    <section className="home-sections" aria-labelledby="home-sections">
      <h2 id="home-sections">{t('home.sections')}</h2>
      <ul>
        {sections.map(({ id, path }) => (
          <li key={id}>
            <Link
              className="home-section"
              to={path}
              aria-labelledby={`home-${id}-label`}
              aria-describedby={`home-${id}-description`}
            >
              <span
                className={`home-section__symbol home-section__symbol--${id}`}
                aria-hidden="true"
              />
              <div>
                <h3 id={`home-${id}-label`}>{t(`nav.${id}`)}</h3>
                <p id={`home-${id}-description`}>{t(`home.${id}`)}</p>
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function HomePage() {
  return (
    <div className="home">
      <section className="hero" aria-labelledby="home-title">
        <div className="hero__content">
          <h1 id="home-title">{t('home.title')}</h1>
          <p className="hero__intro">{t('home.intro')}</p>
          <div className="hero__actions">
            <Link className="primary-link" to="/screening">
              {t('home.start')}
            </Link>
            <Link className="secondary-link" to="/library">
              {t('home.read')}
            </Link>
          </div>
        </div>
        <HomeCarousel />
      </section>
      <HomeSections />
    </div>
  )
}
