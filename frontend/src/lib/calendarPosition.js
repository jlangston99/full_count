/*
 * FILE GUIDE — calendarPosition.js
 * What this is: Slot labels for the year list (1st, before X / 2nd, after X before Y).
 * What the user sees: Calendar position dropdowns on Create/Edit Tournament and Calendar.
 * API endpoints: Values are start | after:{id} | before_league for insert_after_schedule_id.
 */

/**
 * 1st, 2nd, 3rd, 4th, 11th, 21st.
 */
export function ordinal(n) {
  const num = Number(n)
  if (!Number.isFinite(num) || num < 1) {
    return String(n)
  }
  const mod100 = num % 100
  if (mod100 >= 11 && mod100 <= 13) {
    return `${num}th`
  }
  switch (num % 10) {
    case 1:
      return `${num}st`
    case 2:
      return `${num}nd`
    case 3:
      return `${num}rd`
    default:
      return `${num}th`
  }
}

/**
 * Neighbors for slot labels. excludeId is the row being placed (edit / calendar move).
 */
export function calendarNeighbors(rows = [], excludeId = null) {
  return (rows || []).filter((row) => excludeId == null || Number(row.id) !== Number(excludeId))
}

/**
 * Dropdown spots around the current year list.
 * 1st, before X / 2nd, after X before Y / last, after Z.
 */
export function calendarPositionOptions(rows = [], { excludeId } = {}) {
  const events = calendarNeighbors(rows, excludeId)
  if (!events.length) {
    return [{ value: 'start', label: '1st' }]
  }
  const options = [
    {
      value: 'start',
      label: `1st, before ${events[0].name}`,
    },
  ]
  events.forEach((after, index) => {
    const before = events[index + 1]
    const place = index + 2
    options.push({
      value: `after:${after.id}`,
      label: before
        ? `${ordinal(place)}, after ${after.name} before ${before.name}`
        : `${ordinal(place)}, after ${after.name}`,
    })
  })
  return options
}

/**
 * Slot immediately before the league row, else start of the year.
 */
export function defaultCalendarPositionValue(rows = []) {
  const events = calendarNeighbors(rows)
  const leagueIndex = events.findIndex((row) => row.kind === 'league')
  if (leagueIndex <= 0) {
    return 'start'
  }
  return `after:${events[leagueIndex - 1].id}`
}

/**
 * Calendar row this tournament occupies (family / playoffs / GAC collapse to one row).
 */
export function calendarRowForTournament(rows = [], tournament) {
  if (!tournament) {
    return null
  }
  if (tournament.family_key) {
    return (
      rows.find((row) => row.kind === 'family' && row.family_key === tournament.family_key) || null
    )
  }
  if (tournament.type === 'gac') {
    return rows.find((row) => row.kind === 'gac') || null
  }
  if (tournament.type === 'postseason_i') {
    return rows.find((row) => row.kind === 'playoffs') || null
  }
  return (
    rows.find(
      (row) => row.kind === 'tournament' && Number(row.tournament_id) === Number(tournament.id),
    ) || null
  )
}

/**
 * start | after:{id} for the row at this schedule id.
 */
export function calendarSlotValue(rows = [], rowId) {
  const index = (rows || []).findIndex((row) => Number(row.id) === Number(rowId))
  if (index < 0) {
    return defaultCalendarPositionValue(rows)
  }
  if (index === 0) {
    return 'start'
  }
  return `after:${rows[index - 1].id}`
}

/**
 * start | after:{id} for where this event already sits.
 */
export function currentCalendarPositionValue(rows = [], tournament) {
  const own = calendarRowForTournament(rows, tournament)
  if (!own) {
    return defaultCalendarPositionValue(rows)
  }
  return calendarSlotValue(rows, own.id)
}

/**
 * Resolve the editor's stored value onto a real option (before_league → slot before League).
 */
export function resolveCalendarPositionValue(value, rows = [], tournament = null) {
  if (!value || value === 'before_league') {
    return tournament ? currentCalendarPositionValue(rows, tournament) : defaultCalendarPositionValue(rows)
  }
  return value
}

/**
 * New id order after moving `movingId` to the chosen slot.
 */
export function orderAfterCalendarSlot(rows = [], movingId, insertValue) {
  const moving = rows.find((row) => Number(row.id) === Number(movingId))
  if (!moving) {
    return rows.map((row) => row.id)
  }
  const others = rows.filter((row) => Number(row.id) !== Number(movingId))
  let index = others.length
  if (insertValue === 'start') {
    index = 0
  } else if (String(insertValue).startsWith('after:')) {
    const afterId = Number(String(insertValue).slice(6))
    const anchor = others.findIndex((row) => Number(row.id) === afterId)
    index = anchor < 0 ? others.length : anchor + 1
  }
  const next = [...others]
  next.splice(index, 0, moving)
  return next.map((row) => row.id)
}
