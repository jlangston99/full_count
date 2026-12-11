/*
 * FILE GUIDE — CollapsibleSection.jsx
 * What this is: Show/Hide toggle wrapper for titled content blocks.
 * What the user sees: Collapsible sections respecting global expand/collapse pref.
 * API endpoints: None
 */
// --- Section: Imports ---
import { useId } from 'react'

import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'


// --- Section: Constants ---
export const collapseToggleClass =
  'shrink-0 border border-rule bg-paper-raised px-2.5 py-1 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted transition hover:border-rule-strong hover:text-ink'

/**
 * Show/Hide button controlling a collapsible section.
 */
export function CollapseToggle({
  expanded,
  onToggle,
  expandedLabel = 'Hide ▴',
  collapsedLabel = 'Show ▾',
  ariaControls,
  className = collapseToggleClass,
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={expanded}
      aria-controls={ariaControls}
      className={className}
    >
      {expanded ? expandedLabel : collapsedLabel}
    </button>
  )
}

const HEADING_CLASS = {
  h2: 'font-display text-lg font-bold text-ink',
  h3: 'font-display text-base font-bold text-ink',
  h4: 'font-display text-sm font-bold text-ink',
}

/**
 * Titled block that can expand or collapse its children.
 */
export function CollapsibleSection({
  title,
  subtitle = null,
  action = null,
  children,
  className = '',
  headerClassName = '',
  bodyClassName = '',
  collapsible = true,
  defaultExpanded,
  followExpandAll = true,
  headingLevel = 'h3',
  collapsedLabel = 'Show ▾',
  expandedLabel = 'Hide ▴',
}) {
  const [expanded, setExpanded] = useCollapsibleExpanded(defaultExpanded, { followExpandAll })
  const contentId = useId()
  const Heading = headingLevel
  const headingClass = HEADING_CLASS[headingLevel] || HEADING_CLASS.h3

  return (
    <div className={className} data-follow-expand-all={followExpandAll ? 'true' : 'false'}>
      {title || subtitle || action || collapsible ? (
        <div className={`flex items-start justify-between gap-3 ${headerClassName}`}>
          <div className="min-w-0">
            {title ? <Heading className={headingClass}>{title}</Heading> : null}
            {subtitle ? <p className="mt-1 text-sm text-ink-muted">{subtitle}</p> : null}
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
            {action}
            {collapsible ? (
              <CollapseToggle
                expanded={expanded}
                onToggle={() => setExpanded((value) => !value)}
                expandedLabel={expandedLabel}
                collapsedLabel={collapsedLabel}
                ariaControls={contentId}
              />
            ) : null}
          </div>
        </div>
      ) : null}
      {!collapsible || expanded ? (
        <div id={contentId} className={bodyClassName}>
          {children}
        </div>
      ) : null}
    </div>
  )
}

export default CollapsibleSection
