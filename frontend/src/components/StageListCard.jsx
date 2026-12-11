/*
 * FILE GUIDE — StageListCard.jsx
 * What this is: Collapsible wrapper for one tournament stage in list authoring mode.
 * What the user sees: Stage identity (number, name, format) always; body toggles per card.
 * API endpoints: None
 */
import { useId } from 'react'

import { CollapseToggle } from './CollapsibleSection.jsx'
import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'

/**
 * One list-mode stage card with independent expand/collapse (opts out of page expand-all).
 */
export function StageListCard({
  title,
  subtitle = null,
  actions = null,
  children,
  className = 'rounded-2xl border border-rule bg-paper-raised p-4',
  defaultExpanded = true,
}) {
  const [expanded, setExpanded] = useCollapsibleExpanded(defaultExpanded, { followExpandAll: false })
  const contentId = useId()

  return (
    <div className={className} data-follow-expand-all="false" data-expanded={expanded ? 'true' : 'false'}>
      <div className="flex items-center justify-between gap-3 border-b border-rule pb-4">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-ink">{title}</p>
          {subtitle ? <p className="mt-0.5 text-xs text-ink-muted">{subtitle}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
          {actions}
          <CollapseToggle
            expanded={expanded}
            onToggle={() => setExpanded((value) => !value)}
            ariaControls={contentId}
            collapsedLabel="Expand ▾"
            expandedLabel="Shrink ▴"
          />
        </div>
      </div>
      {expanded ? (
        <div id={contentId} className="mt-3">
          {children}
        </div>
      ) : null}
    </div>
  )
}

export default StageListCard
