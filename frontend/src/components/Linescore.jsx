/*
 * FILE GUIDE — Linescore.jsx
 * What this is: Inning-by-inning runs line for a finished game.
 * What the user sees: R H E row across innings 1–9+ (or fewer when mercy ends early).
 * API endpoints: None
 */
// --- Section: Imports ---
import TeamMark from './TeamMark.jsx'
import { HelpTip } from './AuthoringKit.jsx'
import { getBrandRowStyle, statusLabel } from '../lib/format.js'
import { RESULTS_TIPS } from '../lib/gameplayFieldTips.js'

/**
 * React component: Linescore.
 */
function Linescore({ game }) {
  const awayScores = game?.inning_scores?.away || []
  const homeScores = game?.inning_scores?.home || []
  const endedReason = game?.inning_scores?.ended_reason
  const parentWinNote =
    endedReason === 'parent_win'
      ? game?.inning_scores?.result_note || game?.result_note || 'The parent team always wins.'
      : null
  const playedInnings = Math.max(awayScores.length, homeScores.length, 0)
  // Mercy and parent-win games show only the innings that were recorded.
  const innings = endedReason === 'mercy_rule' || endedReason === 'parent_win'
    ? Math.max(playedInnings, 1)
    : Math.max(playedInnings, 9)

  const footerLabel = parentWinNote
    ? parentWinNote
    : endedReason === 'mercy_rule'
      ? `Final — mercy rule (${playedInnings} inn.)`
      : statusLabel(game?.status)

  return (
    <div className="overflow-x-auto border border-rule">
      <table className="min-w-full text-left">
        <thead className="bg-paper-deep">
          <tr>
            <th className="px-3 py-3 text-left text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-muted">
              Club
            </th>
            {Array.from({ length: innings }, (_, index) => (
              <th
                key={index + 1}
                className="px-3 py-3 text-center text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-muted"
              >
                {index + 1}
              </th>
            ))}
            <th className="px-3 py-3 text-center text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-muted">
              <span className="inline-flex items-center justify-center gap-1">
                R
                <HelpTip content={RESULTS_TIPS.linescoreRuns} label="About runs" />
              </span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule bg-paper-raised">
          {[
            { team: game?.away_team, scores: awayScores, total: game?.away_score },
            { team: game?.home_team, scores: homeScores, total: game?.home_score },
          ].map(({ team, scores, total }) => (
            <tr
              key={team?.id || team?.abbreviation || total}
              className="hover:bg-paper-deep/70"
              style={team ? getBrandRowStyle(team) : undefined}
            >
              <td className="px-3 py-2.5">
                <TeamMark team={team} size="xs" link labelClassName="text-sm font-semibold text-ink" />
              </td>
              {Array.from({ length: innings }, (_, index) => (
                <td key={index} className="px-2.5 py-2.5 text-center text-sm font-medium text-ink">
                  {scores[index] ?? '-'}
                </td>
              ))}
              <td className="px-2.5 py-2.5 text-center text-base font-semibold text-ink">{total ?? '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="border-t border-rule bg-paper-deep px-3 py-2 text-right text-xs uppercase tracking-[0.18em] text-ink-muted">
        {footerLabel}
      </div>
    </div>
  )
}

export default Linescore
