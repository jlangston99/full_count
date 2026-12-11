/*
 * FILE GUIDE — AppSection.jsx
 * What this is: Page layout primitives — header, panel, grids, loading/error states.
 * What the user sees: Consistent page chrome and collapsible sections.
 * API endpoints: None
 */
// --- Section: Imports ---
import { useId, Children, Component } from 'react'
import { Link } from 'react-router-dom'

import { isBackendUnreachableError } from '../lib/devRecovery.js'
import { LOADING_LOGO_PATH } from '../lib/format.js'
import { useAuthoringDensity } from './AuthoringKit.jsx'
import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'
import BackendRecoveryPanel from './BackendRecoveryPanel.jsx'
import PillBadge from './PillBadge.jsx'
import { CollapseToggle } from './CollapsibleSection.jsx'

/**
 * Page title block with eyebrow, subtitle, meta pills, and action buttons.
 * `showBack` kept for call-site compat; Back lives in the app sticky banner (SIM-447).
 */
export function PageHeader({
  eyebrow,
  title,
  subtitle,
  meta = [],
  actions = null,
}) {
  const actionRow = actions ? <div className="flex flex-wrap gap-3">{actions}</div> : null

  return (
    <div className="flex flex-col gap-4 border-b border-rule pb-5 lg:flex-row lg:items-end lg:justify-between">
      <div className="space-y-3">
        {eyebrow ? (
          <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">
            {eyebrow}
          </p>
        ) : null}
        <div>
          <h1 className="font-display text-3xl font-bold tracking-tight text-ink">{title}</h1>
          {subtitle ? (
            <p className="mt-2 text-sm leading-6 text-ink-muted">{subtitle}</p>
          ) : null}
        </div>
        {meta.length ? (
          <div className="flex flex-wrap gap-2">
            {meta.map((item) => {
              const badge = (
                <PillBadge
                  tone={item.tone}
                  label={item.label}
                  value={item.value}
                />
              )
              if (!item.to) {
                return (
                  <span key={`${item.label}-${item.value}`}>
                    {badge}
                  </span>
                )
              }
              return (
                <Link
                  key={`${item.label}-${item.value}`}
                  to={item.to}
                  className="transition hover:brightness-95"
                  title={item.title || `Open ${item.label}`}
                >
                  <PillBadge tone={item.tone || 'accent'} label={item.label} value={item.value} />
                </Link>
              )
            })}
          </div>
        ) : null}
      </div>
      {actionRow}
    </div>
  )
}

/**
 * Bordered content section with optional collapsible body.
 */
export function Panel({
  title,
  subtitle,
  action = null,
  children,
  className = '',
  collapsible = Boolean(title),
  defaultExpanded,
  followExpandAll = true,
  collapsedLabel = 'Show ▾',
  id = undefined,
}) {
  const compact = useAuthoringDensity() === 'compact'
  const [expanded, setExpanded] = useCollapsibleExpanded(
    followExpandAll ? defaultExpanded : Boolean(defaultExpanded),
    { followExpandAll },
  )
  const contentId = useId()

  return (
    <section
      id={id}
      data-expanded={!collapsible || expanded ? 'true' : 'false'}
      data-follow-expand-all={followExpandAll ? 'true' : 'false'}
      className={`border border-rule bg-paper-raised ${compact ? 'p-3' : 'p-5'} ${className}`}
    >
      {title || subtitle || action || collapsible ? (
        <div className={`${compact ? 'mb-2 pb-2' : 'mb-4 pb-4'} flex flex-col gap-3 border-b border-rule sm:flex-row sm:items-end sm:justify-between`}>
          <div>
            {title ? <h2 className="font-display text-xl font-bold text-ink">{title}</h2> : null}
            {subtitle ? <p className="mt-1 text-sm text-ink-muted">{subtitle}</p> : null}
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
            {action}
            {collapsible ? (
              <CollapseToggle
                expanded={expanded}
                onToggle={() => setExpanded((value) => !value)}
                expandedLabel="Hide ▴"
                collapsedLabel={collapsedLabel}
                ariaControls={contentId}
              />
            ) : null}
          </div>
        </div>
      ) : null}
      {!collapsible || expanded ? <div id={contentId}>{children}</div> : null}
    </section>
  )
}

/**
 * Two-column masonry-style layout: children are split into two independent
 * vertical stacks so collapsing a panel only reflows its own column, instead
 * of grid rows reserving the height of the tallest neighbor. Falls back to a
 * single ordered stack below the breakpoint.
 */
export function PanelColumns({
  children,
  className = '',
  gridClassName = 'gap-6 xl:grid-cols-2',
  columnClassName = 'space-y-6',
}) {
  const items = Children.toArray(children)
  const splitIndex = Math.ceil(items.length / 2)
  const columns = [items.slice(0, splitIndex), items.slice(splitIndex)].filter(
    (column) => column.length,
  )

  return (
    <div className={`grid items-start ${gridClassName} ${className}`}>
      {columns.map((column, index) => (
        <div key={index} className={`min-w-0 ${columnClassName}`}>
          {column}
        </div>
      ))}
    </div>
  )
}

/**
 * Responsive grid of labeled statistic cards.
 */
export function StatGrid({ items = [] }) {
  return (
    <div className="grid gap-0 border-y border-rule [grid-template-columns:repeat(auto-fit,minmax(min(100%,11.5rem),1fr))]">
      {items.map((item, index) => (
        <div
          key={item.label}
          className={`min-w-0 border-rule bg-paper-raised p-4 ${index > 0 ? 'border-l' : ''}`}
        >
          <p className="text-[11px] font-semibold uppercase leading-snug tracking-[0.18em] text-ink-faint break-words">
            {item.label}
          </p>
          {typeof item.value === 'string' || typeof item.value === 'number' ? (
            <p className="mt-2 font-display text-2xl font-bold leading-snug text-ink break-words">{item.value}</p>
          ) : (
            <div className="mt-2 min-w-0 break-words">{item.value}</div>
          )}
          {item.help ? <p className="mt-1 text-xs leading-snug text-ink-muted break-words">{item.help}</p> : null}
        </div>
      ))}
    </div>
  )
}

/**
 * Centered loading placeholder with logo and message.
 */
export function LoadingState({ label = 'Loading data...' }) {
  return (
    <div className="border border-rule bg-paper-raised p-8 text-sm text-ink-muted">
      <div className="flex flex-col items-center gap-4 text-center">
        <img src={LOADING_LOGO_PATH} alt="" className="h-16 w-16 object-contain" />
        <p>{label}</p>
      </div>
    </div>
  )
}

/**
 * Red error panel with optional retry button.
 */
export function ErrorState({ error, onRetry = null }) {
  return (
    <div className="border border-danger/40 bg-danger-soft p-5 text-sm text-danger">
      <p className="font-semibold">Request failed</p>
      <p className="mt-2 opacity-90">{error?.message || 'Unable to load this view.'}</p>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 border border-danger/40 bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.22em] text-danger transition hover:bg-paper-deep"
        >
          Retry
        </button>
      ) : null}
    </div>
  )
}

/**
 * Dashed placeholder when a list or table has no rows.
 */
export function EmptyState({ title = 'No data available', description = 'Nothing to show yet.' }) {
  return (
    <div className="border border-dashed border-rule-strong bg-paper-deep/50 p-8 text-center">
      <p className="font-display text-base font-bold text-ink">{title}</p>
      <p className="mt-2 text-sm text-ink-muted">{description}</p>
    </div>
  )
}

/**
 * React error boundary that shows ErrorState instead of a blank crash.
 * Backend-unreachable throws get the dark recovery panel (SIM-462).
 */
export class PageErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      const error = this.state.error
      const retry = () => {
        this.setState({ error: null })
        globalThis.location.reload()
      }
      if (isBackendUnreachableError(error)) {
        return (
          <div className="space-y-4 bg-paper text-ink">
            <BackendRecoveryPanel
              message={error?.message || undefined}
              onRetry={retry}
              retryLabel="Retry"
            />
          </div>
        )
      }
      return <ErrorState error={error} onRetry={retry} />
    }

    return this.props.children
  }
}
