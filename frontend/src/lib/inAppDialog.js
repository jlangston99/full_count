/*
 * FILE GUIDE — inAppDialog.js
 * What this is: Cancel vs confirm settlement for in-app dialogs (SIM-561).
 * What the user sees: N/A — ConfirmDialog / PromptDialog use these outcomes.
 * API endpoints: None
 */

/**
 * One pending confirm. Cancel resolves false; Confirm resolves true.
 */
export function createConfirmSession() {
  let settled = false
  let resolve
  const result = new Promise((res) => {
    resolve = res
  })

  function finish(ok) {
    if (settled) {
      return
    }
    settled = true
    resolve(Boolean(ok))
  }

  return {
    result,
    cancel() {
      finish(false)
    },
    confirm() {
      finish(true)
    },
  }
}

/**
 * One pending prompt. Cancel resolves null; Confirm resolves the typed string.
 */
export function createPromptSession() {
  let settled = false
  let resolve
  const result = new Promise((res) => {
    resolve = res
  })

  function finish(value) {
    if (settled) {
      return
    }
    settled = true
    resolve(value)
  }

  return {
    result,
    cancel() {
      finish(null)
    },
    confirm(value) {
      finish(value == null ? '' : String(value))
    },
  }
}
