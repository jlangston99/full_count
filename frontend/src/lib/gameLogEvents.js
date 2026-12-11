/*
 * FILE GUIDE — gameLogEvents.js
 * What this is: Pure play-by-play event grouping/state helpers.
 * What the user sees: (none directly — GameLog.jsx renders these).
 * API endpoints: None
 */

/** Group consecutive events that share the same inning + half. */
export function groupEventsByHalf(events = []) {
  const groups = []
  for (const event of events) {
    const key = `${event.half || ''}|${event.inning ?? ''}`
    const last = groups[groups.length - 1]
    if (last && last.key === key) {
      last.events.push(event)
    } else {
      groups.push({ key, half: event.half, inning: event.inning, events: [event] })
    }
  }
  return groups
}

/** True when the API attached a usable pre-PA scorebug snapshot. */
export function hasPlayState(event) {
  if (!event) return false
  return (
    event.outs != null ||
    event.bases != null ||
    event.away_score != null ||
    event.home_score != null ||
    event.balls != null ||
    event.strikes != null
  )
}