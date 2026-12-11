/*
 * FILE GUIDE — SimNotice.jsx
 * What this is: Post-simulation success banner with headline links.
 * What the user sees: Green alert with News, Results, and Box score links.
 * API endpoints: None; shows POST /api/sim/* response data
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

/**
 * Show simulation success / failure message with links and optional Retry.
 */
function SimNotice({ notice, onDismiss, onRetry = null, retryLabel = 'Retry last sim' }) {
  if (!notice?.message && !notice?.highlights?.length) {
    return null
  }

  const highlights = notice.highlights || []
  const failed = Boolean(notice.failed)
  const shellClass = failed
    ? 'max-w-xl space-y-2 border border-danger/30 bg-danger-soft px-3 py-2'
    : 'max-w-xl space-y-2 border border-success/30 bg-success-soft px-3 py-2'
  const messageClass = failed ? 'text-xs text-danger' : 'text-xs text-success'

  return (
    <div className={shellClass}>
      {highlights.length ? (
        <ul className="space-y-1">
          {highlights.map((item) => (
            <li key={item.headline} className="text-xs font-semibold leading-snug text-ink">
              {item.headline}
              {item.tournament_id ? (
                <>
                  {' '}
                  <Link to={`/tournaments/${item.tournament_id}`} className="text-link hover:text-link-hover">
                    Bracket →
                  </Link>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className={messageClass}>{notice.message}</p>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {!failed ? (
          <>
            <Link to="/news" className="text-xs font-semibold text-link hover:text-link-hover">
              News feed
            </Link>
            <Link to="/results/latest" className="text-xs font-semibold text-link hover:text-link-hover">
              Full results
            </Link>
            {notice.gameId ? (
              <Link to={`/games/${notice.gameId}`} className="text-xs font-semibold text-link hover:text-link-hover">
                Box score
              </Link>
            ) : null}
          </>
        ) : null}
        {failed && onRetry ? (
          <button
            type="button"
            onClick={onRetry}
            className="border border-danger/40 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger hover:bg-paper-raised"
          >
            {retryLabel}
          </button>
        ) : null}
        {onDismiss ? (
          <button
            type="button"
            onClick={onDismiss}
            className="text-[10px] uppercase tracking-[0.16em] text-ink-faint hover:text-ink"
          >
            Dismiss
          </button>
        ) : null}
      </div>
    </div>
  )
}

export default SimNotice
