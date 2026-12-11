/*
 * FILE GUIDE — BackendDownBanner.jsx
 * What this is: Global banner when GET /api/health fails (API process down).
 * What the user sees: Backend-down alert with Retry connection + supervisor restart hint.
 * API endpoints: GET /api/health
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import { checkApiHealth } from '../lib/api.js'
import BackendRecoveryPanel from './BackendRecoveryPanel.jsx'

const HEALTH_POLL_MS = 4000
const HEALTH_POLL_DOWN_MS = 2500

/**
 * Poll /api/health and show recovery UI when the backend is unreachable.
 * Page reload is intentionally not offered as a substitute for server restart.
 */
function BackendDownBanner() {
  const [down, setDown] = useState(false)
  const [checking, setChecking] = useState(false)
  const [lastError, setLastError] = useState(null)
  const cancelledRef = useRef(false)
  const timerRef = useRef(null)

  const probe = useCallback(async ({ manual = false } = {}) => {
    if (manual) {
      setChecking(true)
    }
    try {
      await checkApiHealth()
      if (!cancelledRef.current) {
        setDown(false)
        setLastError(null)
      }
      return true
    } catch (err) {
      // Health endpoint is a pure reachability probe — any failure means down.
      if (!cancelledRef.current) {
        setDown(true)
        setLastError(err)
      }
      return false
    } finally {
      if (manual && !cancelledRef.current) {
        setChecking(false)
      }
    }
  }, [])

  useEffect(() => {
    cancelledRef.current = false

    async function tick() {
      const ok = await probe()
      if (cancelledRef.current) {
        return
      }
      timerRef.current = window.setTimeout(tick, ok ? HEALTH_POLL_MS : HEALTH_POLL_DOWN_MS)
    }

    tick()
    return () => {
      cancelledRef.current = true
      if (timerRef.current) {
        window.clearTimeout(timerRef.current)
      }
    }
  }, [probe])

  if (!down) {
    return null
  }

  return (
    <BackendRecoveryPanel
      message={
        lastError?.message ||
        'The API on http://127.0.0.1:8000 did not respond. Reloading this page will not restart the server.'
      }
      checking={checking}
      onRetry={() => probe({ manual: true })}
    />
  )
}

export default BackendDownBanner
