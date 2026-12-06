import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { t } from '@shared/i18n'
import './workspace.css'

export function PageHeading({
  title,
  navigation,
  actions,
}: {
  title: string
  navigation?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="work-heading">
      {navigation && (
        <div className="work-heading__navigation">{navigation}</div>
      )}
      <div className="work-heading__row">
        <div>
          <h1>{title}</h1>
        </div>
        {actions && <div className="work-actions">{actions}</div>}
      </div>
    </header>
  )
}

export function SectionNav({
  label,
  items,
}: {
  label: string
  items: { label: string; to: string; current?: boolean }[]
}) {
  return (
    <nav className="work-section-nav" aria-label={label}>
      {items.map((item) => (
        <Link
          key={item.to}
          to={item.to}
          aria-current={item.current ? 'page' : undefined}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  )
}

export function ContextLink({
  to,
  children,
  direction = 'back',
}: {
  to: string
  children: ReactNode
  direction?: 'back' | 'forward'
}) {
  return (
    <Link className="work-context-link" data-direction={direction} to={to}>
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
        <path d="M13 8H3m0 0 4-4M3 8l4 4" />
      </svg>
      <span>{children}</span>
    </Link>
  )
}

export function StatusBadge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'positive' | 'attention'
}) {
  return (
    <span className="work-badge" data-tone={tone}>
      {children}
    </span>
  )
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="work-empty">{children}</p>
}

export function LoadingIndicator() {
  return (
    <span className="work-loading__indicator" aria-hidden="true">
      <span className="work-loading__dots">
        <span />
        <span />
        <span />
      </span>
    </span>
  )
}

export function LoadingState({
  children = t('api.loading'),
  compact = false,
}: {
  children?: ReactNode
  compact?: boolean
}) {
  return (
    <p
      className={compact ? 'work-loading-inline' : 'work-loading'}
      role="status"
    >
      <LoadingIndicator />
      <span>{children}</span>
    </p>
  )
}

export function Field({
  label,
  children,
  wide,
}: {
  label: string
  children: ReactNode
  wide?: boolean
}) {
  return (
    <label className={wide ? 'work-field work-field--wide' : 'work-field'}>
      <span>{label}</span>
      {children}
    </label>
  )
}
