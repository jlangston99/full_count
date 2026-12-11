/*
 * FILE GUIDE — AuthoringNextStrip.jsx
 * What this is: Dismissible next-step strip shown once after create.
 * What the user sees: Inline links under the detail header. Dismiss hides them.
 *   A later visit or refresh does not bring the strip back.
 * API endpoints: None
 */
import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { showsAuthoringNext } from '../lib/authoringNext.js'

const ACTION_CLASS =
  'inline-flex border border-link bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep'
const DISMISS_CLASS =
  'inline-flex border border-rule px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted transition hover:border-rule-strong hover:text-ink'

const LEAD_IN = {
  league: 'League created.',
  team: 'Team created.',
  tournament: 'Tournament created.',
}

/**
 * Skip-able next actions. Renders nothing unless this visit came from create.
 */
export default function AuthoringNextStrip({ kind, actions, onScrollTo = null }) {
  const location = useLocation()
  const [dismissed, setDismissed] = useState(false)

  if (dismissed || !showsAuthoringNext(location.state, kind)) {
    return null
  }

  return (
    <div
      role="region"
      aria-label="Next steps"
      data-testid="authoring-next-strip"
      className="flex flex-wrap items-center gap-3 border border-link/40 bg-paper-deep px-4 py-3"
    >
      <p className="text-sm text-ink">
        <span className="font-semibold">{LEAD_IN[kind] || 'Created.'}</span>{' '}
        <span className="text-ink-muted">Optional next steps.</span>
      </p>
      <div className="flex flex-wrap gap-2">
        {actions.map((action) =>
          action.scrollTo ? (
            <button
              key={action.id}
              type="button"
              className={ACTION_CLASS}
              data-testid={`authoring-next-${action.id}`}
              onClick={() => onScrollTo?.(action.scrollTo)}
            >
              {action.label}
            </button>
          ) : (
            <Link
              key={action.id}
              to={action.to}
              className={ACTION_CLASS}
              data-testid={`authoring-next-${action.id}`}
            >
              {action.label}
            </Link>
          ),
        )}
      </div>
      <button
        type="button"
        className={`${DISMISS_CLASS} ml-auto`}
        data-testid="authoring-next-dismiss"
        onClick={() => setDismissed(true)}
      >
        Dismiss
      </button>
    </div>
  )
}
