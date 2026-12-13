/*
 * FILE GUIDE — GameLog.jsx
 * What this is: Play-by-play event list for a game (SIM-445 scorebug chrome).
 * What the user sees: Sticky half headers + compact pre-PA state, then outcome + count.
 * API endpoints: None; uses /api/games/:id/log
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import PillBadge from './PillBadge.jsx'
import { HelpTip } from './AuthoringKit.jsx'
import { groupEventsByHalf, hasPlayState } from '../lib/gameLogEvents.js'
import { RESULTS_TIPS } from '../lib/gameplayFieldTips.js'

function BasesDiamond({ bases }) {
  const first = Boolean(bases?.first)
  const second = Boolean(bases?.second)
  const third = Boolean(bases?.third)
  const pad = (on) => (on ? 'fill-[var(--accent)] stroke-[var(--accent)]' : 'fill-transparent stroke-[var(--ink-faint)]')
  return (
    <svg viewBox="0 0 40 40" className="h-8 w-8 shrink-0" aria-hidden="true">
      <polygon points="20,6 28,14 20,22 12,14" className={pad(second)} strokeWidth="1.5" />
      <polygon points="28,14 36,22 28,30 20,22" className={pad(first)} strokeWidth="1.5" />
      <polygon points="12,14 20,22 12,30 4,22" className={pad(third)} strokeWidth="1.5" />
    </svg>
  )
}

function Scorebug({ event }) {
  if (!hasPlayState(event)) return null
  const outs = event.outs
  const count =
    event.balls != null && event.strikes != null ? `${event.balls}-${event.strikes}` : null
  return (
    <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted">
      {event.away_score != null && event.home_score != null ? (
        <span className="font-semibold tabular-nums text-ink">
          {event.away_score}–{event.home_score}
        </span>
      ) : null}
      {outs != null ? (
        <span className="tabular-nums">
          {outs} out{outs === 1 ? '' : 's'}
        </span>
      ) : null}
      {event.bases ? <BasesDiamond bases={event.bases} /> : null}
      {count ? (
        <span className="inline-flex items-center gap-1 tabular-nums text-ink">
          Count {count}
          <HelpTip content={RESULTS_TIPS.count} label="About the count" />
        </span>
      ) : null}
    </div>
  )
}

/**
 * React component: Game Log.
 */
function GameLog({ events = [] }) {
  if (!events.length) {
    return (
      <div className="border border-dashed border-rule-strong bg-paper-deep/40 p-6 text-sm text-ink-muted">
        No play-by-play events are available for this game yet.
      </div>
    )
  }

  const groups = groupEventsByHalf(events)

  return (
    <div className="space-y-6">
      {groups.map((group) => (
        <section key={group.key} className="space-y-2">
          <header className="sticky top-0 z-10 border-b border-rule bg-paper/95 px-1 py-2 backdrop-blur-sm">
            <div className="flex flex-wrap items-center gap-2">
              <PillBadge
                label="Inning"
                value={`${group.half || '—'} ${group.inning ?? ''}`}
                tone="accent"
              />
            </div>
          </header>
          <div className="space-y-2">
            {group.events.map((event) => {
              const isPitchingChange = /pitching change/i.test(event.event_text || '')
              return (
                <div
                  key={event.id}
                  className={`border p-3 transition hover:border-rule-strong sm:p-4 ${
                    isPitchingChange
                      ? 'border-accent/50 bg-accent/5'
                      : 'border-rule bg-paper-raised'
                  }`}
                >
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0 space-y-2">
                      <Scorebug event={event} />
                      <div className="flex flex-wrap gap-2">
                        {isPitchingChange ? (
                          <PillBadge label="Event" value="Pitching change" tone="accent" />
                        ) : null}
                        {event.batter_name ? (
                          <PillBadge label="Batter" value={event.batter_name} />
                        ) : null}
                        {event.pitcher_name ? (
                          <PillBadge label="Pitcher" value={event.pitcher_name} />
                        ) : null}
                      </div>
                      <p className="text-sm leading-6 text-ink">{event.event_text}</p>
                    </div>
                    <div className="flex shrink-0 flex-col gap-2 text-xs text-ink-muted">
                      {event.batter_id ? (
                        <Link
                          to={`/players/${event.batter_id}`}
                          className="font-semibold text-link hover:text-link-hover"
                        >
                          View batter
                        </Link>
                      ) : null}
                      {event.pitcher_id ? (
                        <Link
                          to={`/players/${event.pitcher_id}`}
                          className="font-semibold text-link hover:text-link-hover"
                        >
                          View pitcher
                        </Link>
                      ) : null}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      ))}
    </div>
  )
}

export default GameLog
