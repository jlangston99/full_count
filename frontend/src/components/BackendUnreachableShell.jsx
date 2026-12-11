/*
 * FILE GUIDE — BackendUnreachableShell.jsx
 * What this is: Full-viewport dark recoverable shell when world/status (or health) is down.
 * What the user sees: Paper-themed page with recovery panel — never a blank fatal message.
 * API endpoints: Parent Retry typically re-probes /api/world/status and/or /api/health.
 */
import BackendDownBanner from './BackendDownBanner.jsx'
import BackendRecoveryPanel from './BackendRecoveryPanel.jsx'
import { APP_DISPLAY_NAME } from '../lib/branding.js'

/**
 * Dark-mode-first full-page shell for backend-unreachable failures (SIM-462).
 * Always shows an explicit recovery panel; also mounts BackendDownBanner so health
 * polling can clear the global down state once the API returns.
 */
export default function BackendUnreachableShell({
  error = null,
  checking = false,
  onRetry = null,
  eyebrow = APP_DISPLAY_NAME,
  heading = 'Backend is not reachable',
  showHealthBanner = true,
}) {
  const message =
    error?.message ||
    'The API on http://127.0.0.1:8000 did not respond. Reloading this page will not restart the server.'

  return (
    <div className="flex min-h-screen items-center justify-center bg-paper px-4 py-10 text-ink">
      <div className="mx-auto w-full max-w-2xl space-y-4">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">{eyebrow}</p>
          <h1 className="mt-3 font-display text-2xl font-bold text-ink">{heading}</h1>
          <p className="mt-2 text-sm leading-6 text-ink-muted">
            The game shell stayed up so you can restart the API and retry — this is not a blank fatal page.
          </p>
        </div>
        {showHealthBanner ? <BackendDownBanner /> : null}
        <BackendRecoveryPanel message={message} checking={checking} onRetry={onRetry} />
      </div>
    </div>
  )
}
