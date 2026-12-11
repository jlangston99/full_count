/*
 * FILE GUIDE — BackendRecoveryPanel.jsx
 * What this is: Shared dark-mode recovery UI when the API is unreachable (SIM-462).
 * What the user sees: Restart hint, crash log path, Copy hint, Retry connection.
 * API endpoints: None (parent decides Retry — usually /api/health or /api/world/status).
 */
import { useState } from 'react'

import { DEV_CRASH_LOG_PATH, DEV_RESTART_HINT } from '../lib/devRecovery.js'
import { ActionButton, StatusBanner } from './AuthoringKit.jsx'

/**
 * Presentational recovery panel — Retry is supplied by the parent.
 */
export default function BackendRecoveryPanel({
  title = 'Backend is not reachable',
  message = 'The API on http://127.0.0.1:8000 did not respond. Reloading this page will not restart the server.',
  checking = false,
  onRetry = null,
  retryLabel = 'Retry connection',
}) {
  const [copied, setCopied] = useState(false)

  async function handleCopyHint() {
    try {
      await navigator.clipboard.writeText(DEV_RESTART_HINT)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <StatusBanner tone="error" title={title} message={message}>
      <div className="flex flex-col gap-3">
        <p className="text-sm text-ink">
          In the terminal running the supervisor, press <strong className="font-semibold">R</strong> to
          restart both services (or <strong className="font-semibold">B</strong> for backend only). Crash
          snippets land in <code className="text-xs">{DEV_CRASH_LOG_PATH}</code>. If the supervisor is not
          running:
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <code className="max-w-full overflow-x-auto border border-rule bg-paper-raised px-2 py-1 text-xs text-ink">
            {DEV_RESTART_HINT}
          </code>
          <ActionButton type="button" onClick={handleCopyHint}>
            {copied ? 'Copied' : 'Copy hint'}
          </ActionButton>
        </div>
        {onRetry ? (
          <div className="flex flex-wrap gap-2">
            <ActionButton type="button" tone="accent" disabled={checking} onClick={onRetry}>
              {checking ? 'Checking…' : retryLabel}
            </ActionButton>
          </div>
        ) : null}
      </div>
    </StatusBanner>
  )
}
