/*
 * FILE GUIDE — format.js
 * What this is: Display helpers — dates, numbers, team names, logos, and brand colors.
 * What the user sees: Formatted dates, W-L records, team badges, and consistent labels across the app.
 * API endpoints: None; pure formatting and asset URL resolution
 */

// --- Section: Constants ---
const DATE_FALLBACK = '-'

/** First in-world year. Day 1 of this year is the epoch. */
export const SIM_EPOCH_YEAR = 2000

const ISO_DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/
const ISO_DATE_PREFIX = /^(\d{4})-(\d{2})-(\d{2})/

/**
 * ``Day 47, 2006``. Year alone when there is no day. Never months or clock time.
 */
export function formatSimClock(day, year) {
  const yearNum = year == null || year === '' ? null : Number(year)
  const dayNum = day == null || day === '' ? null : Number(day)
  const yearOk = yearNum != null && Number.isFinite(yearNum)
  const dayOk = dayNum != null && Number.isFinite(dayNum)
  if (dayOk && yearOk) {
    return `Day ${Math.trunc(dayNum)}, ${Math.trunc(yearNum)}`
  }
  if (yearOk) {
    return String(Math.trunc(yearNum))
  }
  if (dayOk) {
    return `Day ${Math.trunc(dayNum)}`
  }
  return DATE_FALLBACK
}

/**
 * 1-based day of year for a calendar date (UTC, so ISO strings do not shift).
 */
export function dayOfYearFromParts(year, month, day) {
  const y = Number(year)
  const m = Number(month)
  const d = Number(day)
  if (![y, m, d].every((n) => Number.isFinite(n))) {
    return null
  }
  const utc = Date.UTC(y, m - 1, d)
  const epoch = Date.UTC(y, 0, 1)
  return Math.floor((utc - epoch) / 86400000) + 1
}

/**
 * Parse a stored ISO date (``YYYY-MM-DD``) into ``{ day, year }``.
 * Datetimes with a time component are wall-clock and are ignored.
 *
 * When ``yearHint`` (the authoritative season year) is supplied, the day is
 * measured from that season's Jan 1 anchor. A long season can therefore show
 * Day 367, 2000 for a stored 2001-01-01 date instead of wrapping to Day 1,
 * 2001.
 */
export function simClockFromIso(value, yearHint) {
  if (!value) {
    return null
  }
  const hasYearHint = yearHint != null && yearHint !== ''
  const hintYear = hasYearHint ? Number(yearHint) : null
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) {
      return null
    }
    const year = hintYear != null && Number.isFinite(hintYear) ? hintYear : value.getUTCFullYear()
    const day = hasYearHint
      ? Math.floor(
          (Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate()) - Date.UTC(year, 0, 1)) /
            86400000,
        ) + 1
      : dayOfYearFromParts(value.getUTCFullYear(), value.getUTCMonth() + 1, value.getUTCDate())
    return { day, year }
  }
  const text = String(value).trim()
  if (text.includes('T') || text.includes(' ')) {
    const match = text.match(ISO_DATE_PREFIX)
    if (!match) {
      return null
    }
    // Time-bearing stamps are real-world (news created_at). Do not show them.
    return null
  }
  const match = text.match(ISO_DATE_ONLY)
  if (!match) {
    return null
  }
  const year = hintYear != null && Number.isFinite(hintYear) ? hintYear : Number(match[1])
  const day = hasYearHint
    ? Math.floor(
        (Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])) - Date.UTC(year, 0, 1)) /
          86400000,
      ) + 1
    : dayOfYearFromParts(match[1], match[2], match[3])
  return { day, year }
}

/**
 * Stored ISO date for Day X of Year Y (Day 1 = Jan 1). Leaderboard APIs still filter on Game.date.
 */
export function isoFromSimDay(year, day) {
  const y = Number(year)
  const d = Number(day)
  if (!Number.isFinite(y) || !Number.isFinite(d) || d < 1) {
    return ''
  }
  const utc = new Date(Date.UTC(y, 0, Math.trunc(d)))
  const mm = String(utc.getUTCMonth() + 1).padStart(2, '0')
  const dd = String(utc.getUTCDate()).padStart(2, '0')
  return `${utc.getUTCFullYear()}-${mm}-${dd}`
}

/**
 * Day number from a URL filter that may be ``91`` or a leftover ``YYYY-MM-DD``.
 */
export function normalizeSimDayParam(value) {
  if (value == null || value === '') {
    return ''
  }
  const text = String(value).trim()
  const fromIso = simClockFromIso(text)
  if (fromIso?.day != null) {
    return String(fromIso.day)
  }
  const day = Number(text)
  if (!Number.isFinite(day) || day < 1) {
    return ''
  }
  return String(Math.trunc(day))
}

/**
 * Game / news / result line: prefer ``display_day``, else date, else season year.
 */
export function formatSimWhen(row, yearHint) {
  if (!row) {
    return DATE_FALLBACK
  }
  if (typeof row === 'string' || typeof row === 'number' || row instanceof Date) {
    return formatShortDate(row, yearHint)
  }
  const year = row.season ?? row.year ?? yearHint
  const explicit = row.display_day
  if (explicit) {
    const text = String(explicit)
    if (year != null && /^Day \d+$/.test(text)) {
      return `${text}, ${year}`
    }
    return text
  }
  if (row.date || row.current_date) {
    return formatShortDate(row.date || row.current_date, year)
  }
  return formatSimClock(row.day ?? row.phase_day ?? row.global_day, year)
}

/**
 * Format a stored in-world date as Day X, Year. Wall-clock timestamps are omitted.
 */
export function formatDate(value, options = {}) {
  void options
  return formatShortDate(value)
}

/**
 * Day X, Year from a stored ``YYYY-MM-DD`` (or a Date). Not Mon DD, YYYY.
 */
export function formatShortDate(value, yearHint) {
  const clock = simClockFromIso(value, yearHint)
  if (!clock) {
    return DATE_FALLBACK
  }
  return formatSimClock(clock.day, clock.year)
}

/**
 * Same as formatShortDate — the sim has no clock times.
 */
export function formatDateTime(value, yearHint) {
  return formatShortDate(value, yearHint)
}

/**
 * Format a number with locale grouping, or dash if invalid.
 */
export function formatNumber(value, options = {}) {
  if (value === null || value === undefined || value === '') {
    return DATE_FALLBACK
  }

  const number = Number(value)
  if (Number.isNaN(number)) {
    return DATE_FALLBACK
  }

  return new Intl.NumberFormat('en-US', options).format(number)
}

/**
 * Format large numbers in compact notation (1.2K).
 */
export function formatCompactNumber(value) {
  return formatNumber(value, { notation: 'compact', maximumFractionDigits: 1 })
}

/**
 * Whole-dollar contract money for FA offers / payroll bands (SIM-515).
 * Examples: $8M, $1.5M, $500K, $250.
 */
export function formatContractMoney(value) {
  if (value === null || value === undefined || value === '') {
    return DATE_FALLBACK
  }
  const number = Number(value)
  if (!Number.isFinite(number)) {
    return DATE_FALLBACK
  }
  const dollars = Math.trunc(number)
  const abs = Math.abs(dollars)
  if (abs >= 1_000_000) {
    const millions = abs / 1_000_000
    const body = Number.isInteger(millions) ? String(millions) : millions.toFixed(1).replace(/\.0$/, '')
    return `${dollars < 0 ? '-' : ''}$${body}M`
  }
  if (abs >= 1_000) {
    const thousands = abs / 1_000
    const body = Number.isInteger(thousands) ? String(thousands) : thousands.toFixed(1).replace(/\.0$/, '')
    return `${dollars < 0 ? '-' : ''}$${body}K`
  }
  return `${dollars < 0 ? '-' : ''}$${abs}`
}

/**
 * Fixed-decimal string for stats like .312 or 3.45.
 */
export function formatDecimal(value, digits = 3) {
  if (value === null || value === undefined || value === '') {
    return DATE_FALLBACK
  }

  const number = Number(value)
  if (Number.isNaN(number)) {
    return DATE_FALLBACK
  }

  return number.toFixed(digits)
}

/**
 * Format wins-losses as W-L string.
 */
export function formatRecord(wins, losses) {
  if (wins === null || wins === undefined || losses === null || losses === undefined) {
    return DATE_FALLBACK
  }

  return `${wins}-${losses}`
}

/**
 * Compute win percentage from a row or raw W/L counts.
 */
export function winPctValue(rowOrWins, losses) {
  if (typeof rowOrWins === 'object' && rowOrWins !== null) {
    const row = rowOrWins
    if (row.win_pct != null && row.win_pct !== '') {
      return Number(row.win_pct)
    }
    return (row.wins || 0) / Math.max((row.wins || 0) + (row.losses || 0), 1)
  }

  const wins = Number(rowOrWins) || 0
  const lossTotal = Number(losses) || 0
  return wins / Math.max(wins + lossTotal, 1)
}

/**
 * Display win percentage to N decimal places.
 */
export function formatWinPct(rowOrValue, options = {}) {
  const { digits = 3, asNumber = false, percent = false } = options
  const value = typeof rowOrValue === 'object' && rowOrValue !== null
    ? winPctValue(rowOrValue)
    : Number(rowOrValue)

  if (Number.isNaN(value)) {
    return asNumber ? 0 : DATE_FALLBACK
  }
  if (asNumber) {
    return value
  }

  return percent ? `${(value * 100).toFixed(digits)}%` : value.toFixed(digits)
}

const ROMAN_NUMERAL_PATTERN = /^M{0,4}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$/i
const LABEL_ACRONYMS = new Set(['gac'])

// Enum tokens that should expand to full words in display labels.
const LABEL_EXPANSIONS = { intl: 'International' }

/**
 * Convert a Roman numeral string to an integer.
 */
function romanToInt(roman) {
  const values = { i: 1, v: 5, x: 10, l: 50, c: 100, d: 500, m: 1000 }
  const chars = roman.toLowerCase().split('')
  let sum = 0

  for (let index = 0; index < chars.length; index += 1) {
    const current = values[chars[index]]
    const next = values[chars[index + 1]]
    sum += current < next ? -current : current
  }

  return sum
}

/**
 * True if a word token looks like a valid Roman numeral.
 */
function isRomanNumeralToken(token) {
  if (!token || !/^[ivxlcdm]+$/i.test(token) || !ROMAN_NUMERAL_PATTERN.test(token)) {
    return false
  }

  const value = romanToInt(token)
  return value > 0 && value <= 50
}

/**
 * Title-case one token, preserving acronyms and Roman numerals.
 */
function formatLabelToken(token) {
  const lower = token.toLowerCase()

  if (LABEL_EXPANSIONS[lower]) {
    return LABEL_EXPANSIONS[lower]
  }

  if (LABEL_ACRONYMS.has(lower)) {
    return lower.toUpperCase()
  }

  if (isRomanNumeralToken(token)) {
    return token.toUpperCase()
  }

  return lower.charAt(0).toUpperCase() + lower.slice(1)
}

/**
 * Turn snake_case or raw strings into Title Case labels.
 */
function formatWordsLabel(value) {
  return String(value)
    .replace(/_/g, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .map(formatLabelToken)
    .join(' ')
}

/**
 * Human-readable label for a status/phase enum value.
 */
export function statusLabel(value) {
  if (!value) {
    return 'Unknown'
  }

  return formatWordsLabel(value)
}

/**
 * Combine an optional event name with Day X, Year.
 */
export function formatPhaseDay(phase, day, year) {
  const clock = formatSimClock(day, year)
  if (!phase) {
    return clock
  }
  if (clock === DATE_FALLBACK) {
    return statusLabel(phase)
  }
  return `${clock} · ${statusLabel(phase)}`
}

/**
 * Build the season/event/day line shown in the app header.
 * `eventName` is the competition the clock is in (or League / Offseason).
 */
export function formatSeasonHeader(state, eventName = null) {
  if (!state?.season) {
    return 'Commissioner mode — sim, review, and manage the federation.'
  }

  const year = state.year ?? state.season
  const fromDate = simClockFromIso(state.current_date, year)
  // SIM-339: prefer season-monotonic day from the API over calendar year-day.
  const dayValue =
    state.day ?? state.season_progress_day ?? fromDate?.day ?? state.global_day ?? state.phase_day
  const parts = [formatSimClock(dayValue, year)]
  if (eventName) {
    parts.push(eventName)
  }

  if (state.game_number != null && state.game_number !== '') {
    parts.push(`Game ${formatNumber(state.game_number, { maximumFractionDigits: 0 })}`)
  }

  return parts.join(' · ')
}

/**
 * Alias for statusLabel — title-case any enum string.
 */
export function titleCase(value) {
  return statusLabel(value)
}

/**
 * Best display name for a team object, or TBD.
 */
export function teamName(team) {
  if (!team) {
    return 'TBD'
  }

  return (
    team.display_name ||
    team.team_name ||
    [team.name, team.nick_name].filter(Boolean).join(' ') ||
    team.abbreviation ||
    'TBD'
  )
}

/**
 * Joined visible length for location + nick (single space when both present).
 * Multi-elim loss suffixes are applied outside this helper and do not count.
 */
function teamNamePartsJoinedLength(location, nick) {
  if (location && nick) {
    return location.length + 1 + nick.length
  }
  return (location || nick || '').length
}

/**
 * Joined visible label from parts (single space when both present).
 */
export function joinTeamNameParts(location, nick) {
  return [location, nick].filter(Boolean).join(' ')
}

/**
 * Final hard cap so joined visible label never exceeds limit.
 * Prefers keeping the nick span; slices a single over-long part when needed.
 */
function clampTeamNameParts(location, nick, limit) {
  const loc = location || ''
  const nickname = nick || ''
  if (teamNamePartsJoinedLength(loc, nickname) <= limit) {
    return { location: loc, nick: nickname }
  }
  if (nickname && nickname.length <= limit) {
    return { location: '', nick: nickname }
  }
  if (nickname) {
    return { location: '', nick: nickname.slice(0, limit) }
  }
  return { location: '', nick: loc.slice(0, limit) }
}

/**
 * Location vs nickname parts for matchup typography.
 * Prefer `name` / `nick_name` (do not parse `display_name`).
 * When nick is empty, `nick` falls back to `name` so the emphasized span still has text.
 *
 * Optional `maxChars` applies a compact ladder on the joined visible label
 * (single space between parts when both present; loss suffixes are not included):
 * 1. name + nick_name if joined length ≤ maxChars
 * 2. else abbreviation + nick_name if joined length ≤ maxChars
 * 3. else abbreviation only
 * 4. hard-clamp any remaining over-budget string to maxChars
 */
export function formatTeamNameParts(team, { maxChars } = {}) {
  if (!team) {
    return { location: '', nick: 'TBD' }
  }

  const location = String(team.name || '').trim()
  const nick = String(team.nick_name || '').trim()
  const abbreviation = String(team.abbreviation || '').trim()
  const limit =
    maxChars != null && Number.isFinite(Number(maxChars)) ? Number(maxChars) : null

  if (limit != null) {
    let parts
    if (nick) {
      if (teamNamePartsJoinedLength(location, nick) <= limit) {
        parts = { location, nick }
      } else if (abbreviation && teamNamePartsJoinedLength(abbreviation, nick) <= limit) {
        parts = { location: abbreviation, nick }
      } else if (abbreviation) {
        parts = { location: '', nick: abbreviation }
      } else {
        parts = { location, nick }
      }
    } else if (location) {
      // Empty nick — same SIM-419 fallback (bold the name) before measuring.
      if (location.length <= limit) {
        parts = { location: '', nick: location }
      } else if (abbreviation) {
        parts = { location: '', nick: abbreviation }
      } else {
        parts = { location: '', nick: location }
      }
    } else {
      const fallback =
        String(team.display_name || team.team_name || abbreviation || '').trim() || 'TBD'
      if (abbreviation && fallback.length > limit && fallback !== abbreviation) {
        parts = { location: '', nick: abbreviation }
      } else {
        parts = { location: '', nick: fallback }
      }
    }
    return clampTeamNameParts(parts.location, parts.nick, limit)
  }

  if (nick) {
    return { location, nick }
  }
  if (location) {
    return { location: '', nick: location }
  }

  const fallback =
    String(team.display_name || team.team_name || abbreviation || '').trim() || 'TBD'
  return { location: '', nick: fallback }
}

/**
 * Compact club identity for pool standings Club cells (SIM-552).
 * Uses the SIM-420 ladder at `maxChars` (default 20). National teams keep
 * location/name only. Spot suffixes are applied by the caller and stay
 * outside this budget. Empty nickname uses the SIM-419 fallback; never an em dash.
 */
export function compactClubPoolIdentity(team, { maxChars = 20 } = {}) {
  if (!team) {
    return ''
  }
  if (team.is_national) {
    return String(team.name || '').trim()
  }
  const { location, nick } = formatTeamNameParts(team, { maxChars })
  return joinTeamNameParts(location, nick)
}

/**
 * Best display name for a league, or Independent.
 */
export function leagueName(league) {
  if (!league) {
    return 'Independent'
  }

  return league.name || league.abbreviation || 'Independent'
}

/**
 * First letters of up to two words for avatar fallback.
 */
export function initials(value = '') {
  return value
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join('')
    .toUpperCase()
}

/**
 * Wins needed to clinch a best-of / series_length series (engine: length // 2 + 1).
 * SIM-466: display framing is “first to X”, not raw max games.
 */
export function winsNeededForSeriesLength(seriesLength) {
  const length = Number(seriesLength)
  if (!Number.isFinite(length) || length <= 0) {
    return null
  }
  return Math.floor(length / 2) + 1
}

/**
 * Human copy for series length: ``first to 4 wins``.
 * Pass ``paren: true`` for ``(first to 4 wins)``.
 * Single-game series returns ``first to 1 win`` (or paren form); callers may hide instead.
 */
export function formatFirstToWins(seriesLength, { paren = false } = {}) {
  const winsNeeded = winsNeededForSeriesLength(seriesLength)
  if (winsNeeded == null) {
    return null
  }
  const noun = winsNeeded === 1 ? 'win' : 'wins'
  const text = `first to ${winsNeeded} ${noun}`
  return paren ? `(${text})` : text
}

/**
 * Authoring select label: ``Best of 7 (first to 4 wins)`` / ``1 — single game``.
 */
export function formatBestOfSelectLabel(seriesLength) {
  const length = Number(seriesLength)
  if (!Number.isFinite(length) || length <= 0) {
    return null
  }
  if (length === 1) {
    return '1 — single game'
  }
  const paren = formatFirstToWins(length, { paren: true })
  return paren ? `Best of ${length} ${paren}` : `Best of ${length}`
}

/**
 * Bracket / match chip: full ``FIRST TO 4 WINS`` or compact ``FT4``.
 */
export function formatSeriesLengthChip(seriesLength, { compact = false } = {}) {
  const length = Number(seriesLength)
  if (!Number.isFinite(length) || length <= 0) {
    return null
  }
  if (length === 1) {
    return compact ? '1G' : 'SINGLE GAME'
  }
  const winsNeeded = winsNeededForSeriesLength(length)
  if (winsNeeded == null) {
    return null
  }
  return compact ? `FT${winsNeeded}` : `FIRST TO ${winsNeeded} WINS`
}

/**
 * Extract hex colors embedded in a logo filename, first to last, unique.
 * Slot 0 is primary, 1 secondary, 2 tertiary, 3 quaternary. Repeats are
 * skipped so a dumped palette still yields four distinct brand colours.
 */
export function parseLogoPalette(logoPath, limit = 4) {
  if (!logoPath || typeof logoPath !== 'string') {
    return []
  }

  const filename = logoPath.split('/').pop() || ''
  const stem = filename.replace(/\.png$/i, '')
  const seen = new Set()
  const palette = []
  for (const part of stem.split('_')) {
    if (!/^[0-9A-Fa-f]{6}$/.test(part)) continue
    const hex = `#${part.toUpperCase()}`
    if (seen.has(hex)) continue
    seen.add(hex)
    palette.push(hex)
    if (palette.length >= limit) break
  }
  return palette
}

/**
 * Resolve primary/secondary/tertiary/quaternary colors for an entity.
 * Filename order wins when hex groups are present so a seeded DB that still
 * holds the old last-two pair does not override the flipped palette.
 */
export function getBrandColors(entity) {
  const source = entity ?? {}
  const palette = parseLogoPalette(source.logo_path || source.logo_paths?.main)
  const primary = palette[0] || source.color_primary || '#1c1917'
  const secondary = palette[1] || source.color_secondary || '#1e3a5f'
  const tertiary = palette[2] || source.color_tertiary || null
  const quaternary = palette[3] || source.color_quaternary || null

  return {
    primary,
    secondary,
    tertiary,
    quaternary,
  }
}

/**
 * Pick a brand color dark enough to use as type on paper. Falls back to ink.
 */
export function brandTextColor(entity) {
  const { primary, secondary } = getBrandColors(entity)
  const darker = hexLuminance(primary) <= hexLuminance(secondary) ? primary : secondary
  return hexLuminance(darker) < 0.45 ? darker : '#1c1917'
}

/**
 * Team identity text (name / nickname / abbreviation) on the current surface.
 * Branded rows set --brand-identity-text to their standings-bar text color;
 * elsewhere fall back to the team's readable brand color (SIM-513).
 */
export function brandIdentityTextStyle(entity) {
  return { color: `var(--brand-identity-text, ${brandTextColor(entity)})` }
}

/**
 * City/location text on branded surfaces. Rows and panels set
 * --brand-city-text to the contrast-safe type color; unbranded surfaces fall
 * back to the semantic city token (SIM-513).
 */
export function brandCityTextStyle() {
  return { color: 'var(--brand-city-text, var(--city-text))' }
}

function hexLuminance(hex) {
  if (!hex || typeof hex !== 'string' || !hex.startsWith('#') || hex.length < 7) {
    return 1
  }
  const r = Number.parseInt(hex.slice(1, 3), 16) / 255
  const g = Number.parseInt(hex.slice(3, 5), 16) / 255
  const b = Number.parseInt(hex.slice(5, 7), 16) / 255
  const toLin = (channel) => (channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
  return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b)
}

/**
 * Inline styles for a branded header context bar.
 */
export function getBrandContextBarStyle(entity) {
  const { primary, secondary, tertiary, quaternary } = getBrandColors(entity)
  const style = {
    backgroundColor: secondary,
    color: primary,
  }

  if (tertiary && quaternary) {
    style.border = `2px solid ${tertiary}`
    style.boxShadow = `0 0 0 2px ${quaternary}`
  } else if (tertiary) {
    style.border = `2px solid ${tertiary}`
  }

  return style
}

/**
 * Inline styles for a select inside a branded bar.
 */
export function getBrandContextSelectStyle(entity) {
  const { primary, secondary, tertiary } = getBrandColors(entity)
  return {
    backgroundColor: secondary,
    color: primary,
    borderColor: tertiary || withAlpha(primary, '55') || primary,
  }
}

/**
 * Append alpha hex suffix to a #RRGGBB color.
 */
function withAlpha(hex, alphaHex = '33') {
  if (!hex || typeof hex !== 'string' || !hex.startsWith('#') || hex.length !== 7) {
    return null
  }
  return `${hex}${alphaHex}`
}

/**
 * Subtle diagonal gradient using entity brand colors.
 */
export function getBrandGradientStyle(entity, angle = 135) {
  const { primary, secondary } = getBrandColors(entity)
  return {
    background: `linear-gradient(${angle}deg, ${withAlpha(primary, '22') || primary} 0%, ${withAlpha(secondary, '14') || secondary} 100%)`,
    // SIM-513: city text on branded panels uses an explicit semantic token.
    '--brand-city-text': 'var(--city-text)',
  }
}

/**
 * #RRGGBB or null. Accepts a leading hash and either case.
 */
export function normalizeHexColor(value) {
  if (typeof value !== 'string') {
    return null
  }
  const match = value.trim().match(/^#?([0-9A-Fa-f]{6})$/)
  if (!match) {
    return null
  }
  return `#${match[1].toUpperCase()}`
}

/**
 * Authored standings bar, or null when the logo/color fallback should paint.
 * Shape: { bars: 1–4 hexes, background, text }.
 */
export function parseAuthoredStandingsBar(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return null
  }
  const bars = Array.isArray(value.bars) ? value.bars.map(normalizeHexColor) : []
  if (!bars.length || bars.length > 4 || bars.some((hex) => !hex)) {
    return null
  }
  const background = normalizeHexColor(value.background)
  const text = normalizeHexColor(value.text)
  if (!background || !text) {
    return null
  }
  return { bars, background, text }
}

const STANDINGS_WHITE = '#FFFFFF'
const STANDINGS_BLACK = '#000000'

function uniqueStandingsHexes(bars) {
  const unique = []
  const seen = new Set()
  for (const hex of bars) {
    const normalized = normalizeHexColor(hex)
    if (!normalized || seen.has(normalized)) {
      continue
    }
    seen.add(normalized)
    unique.push(normalized)
  }
  return unique
}

/**
 * Default type/fill when the logo palette is two colors, or three with black
 * and white in the mix.
 *
 * Two colors: white is always type; else black is always the fill.
 * Three colors including black and white: the other color fills; whichever of
 * black/white is listed first is type.
 */
function defaultStandingsPaint(bars) {
  const unique = uniqueStandingsHexes(bars)
  if (unique.length === 2) {
    if (unique.includes(STANDINGS_WHITE)) {
      return {
        text: STANDINGS_WHITE,
        background: unique.find((hex) => hex !== STANDINGS_WHITE),
      }
    }
    if (unique.includes(STANDINGS_BLACK)) {
      return {
        text: unique.find((hex) => hex !== STANDINGS_BLACK),
        background: STANDINGS_BLACK,
      }
    }
    return null
  }
  if (
    unique.length === 3 &&
    unique.includes(STANDINGS_WHITE) &&
    unique.includes(STANDINGS_BLACK)
  ) {
    const background = unique.find((hex) => hex !== STANDINGS_WHITE && hex !== STANDINGS_BLACK)
    const text = bars
      .map(normalizeHexColor)
      .find((hex) => hex === STANDINGS_WHITE || hex === STANDINGS_BLACK)
    if (!background || !text) {
      return null
    }
    return { text, background }
  }
  return null
}

/**
 * Logo filename palette, then stored primary/secondary. Same paint as a team
 * with no authored bar.
 *
 * Two-color palettes: white is always type (other color fills); black is always
 * the fill (other color is type). Black + white becomes black fill, white type.
 * Three colors with black and white: the other color fills; first-listed
 * black or white is type.
 */
export function defaultStandingsBar(entity) {
  const { primary, secondary, tertiary, quaternary } = getBrandColors(entity)
  const bars = [primary, secondary, tertiary, quaternary].filter(Boolean)
  const pairPaint = defaultStandingsPaint(bars)
  return {
    bars,
    background: pairPaint?.background || secondary,
    text: pairPaint?.text || primary,
  }
}

/**
 * Why a draft bar cannot be saved, or null when it is the logo default or valid.
 */
export function standingsBarError(bar) {
  if (bar == null) {
    return null
  }
  if (!parseAuthoredStandingsBar(bar)) {
    return 'Standings bar needs 1 to 4 #RRGGBB colors, plus background and text.'
  }
  return null
}

function rowStyleFromBar({ bars, background, text }) {
  const lum = hexLuminance(background)
  const alpha = lum < 0.2 ? '3D' : lum < 0.45 ? '52' : '70'
  const wash = withAlpha(background, alpha) || background
  const stripe = 7
  const stops = []
  bars.forEach((color, index) => {
    const start = index * stripe
    const end = (index + 1) * stripe
    stops.push(`${color} ${start}px`, `${color} ${end}px`)
  })
  const washStart = bars.length * stripe
  stops.push(`${wash} ${washStart}px`, `${wash} 100%`)
  return {
    backgroundColor: wash,
    backgroundImage: `linear-gradient(90deg, ${stops.join(', ')})`,
    color: text,
    // SIM-513: name/nickname/abbr and city metadata share the row's
    // contrast-safe standings-bar type color on branded rows.
    '--brand-identity-text': text,
    '--brand-city-text': text,
    '--brand-bar-count': String(bars.length),
    '--brand-bar-size': `${stripe}px`,
  }
}

/**
 * Standings / list row. An authored standings_bar wins. Otherwise left stripes
 * follow the logo palette, with a secondary wash and primary type — except a
 * two-color palette that includes white (type) or black (fill), or three
 * colors with black and white (other color fills; first-listed black/white
 * is type). Bars stay
 * fully opaque so 3rd/4th colors show even when the wash is the same as color 2.
 */
export function getBrandRowStyle(entity) {
  const authored = parseAuthoredStandingsBar(entity?.standings_bar)
  if (authored) {
    return rowStyleFromBar(authored)
  }
  return rowStyleFromBar(defaultStandingsBar(entity))
}

/**
 * Panel background gradient from brand colors.
 */
export function getBrandPanelStyle(entity) {
  return getBrandGradientStyle(entity, 135)
}

/**
 * Gradient background blending away and home team colors.
 */
export function getMatchupCardStyle(awayTeam, homeTeam) {
  const away = getBrandColors(awayTeam)
  const home = getBrandColors(homeTeam)
  return {
    background: `linear-gradient(135deg, ${withAlpha(away.primary, '18') || away.primary} 0%, ${withAlpha(home.primary, '14') || home.primary} 50%, ${withAlpha(home.secondary, '0c') || home.secondary} 100%)`,
    // SIM-513: city/location labels on matchup cards stay semantic.
    '--brand-city-text': 'var(--city-text)',
  }
}

const LOGO_VARIANTS = ['main', 'small', 'insig', 'wordmark']
// alt / throwback / home / away live on logo_paths and the team page, but are
// not automatic fallbacks for compact cells.

const LOGO_ORDER_BY_SIZE = {
  header: ['insig', 'small', 'main', 'wordmark'],
  game: ['insig', 'small', 'main', 'wordmark'],
  xs: ['small', 'insig', 'main', 'wordmark'],
  sm: ['small', 'insig', 'main', 'wordmark'],
  md: ['main', 'insig', 'small', 'wordmark'],
  lg: ['main', 'wordmark', 'insig', 'small'],
}

/**
 * Stable key for tracking logo usage per entity per frame.
 */
export function getEntityLogoKey(entity) {
  if (!entity) {
    return null
  }
  if (entity.id != null) {
    return `id:${entity.id}`
  }
  return entity.abbreviation || entity.name || null
}

/**
 * Normalize exclude argument to a Set of logo paths.
 */
function normalizeExcludeSet(exclude) {
  if (exclude instanceof Set) {
    return exclude
  }
  if (Array.isArray(exclude)) {
    return new Set(exclude.filter(Boolean))
  }
  if (exclude) {
    return new Set([exclude])
  }
  return new Set()
}

/**
 * Pick the primary logo path from entity logo_paths.
 */
export function getMainLogoPath(entity) {
  if (!entity) {
    return null
  }
  if (entity.logo_paths?.main) {
    return entity.logo_paths.main
  }
  const allowed = Object.values(entity.logo_paths || {}).filter(Boolean)
  if (allowed.length && entity.logo_path && !allowed.includes(entity.logo_path)) {
    return allowed[0]
  }
  return entity.logo_path || null
}

/**
 * Ordered logo paths to try for a given display size.
 */
export function listLogoPathCandidates(entity, size = 'md', exclude = []) {
  const excludeSet = normalizeExcludeSet(exclude)
  const order = LOGO_ORDER_BY_SIZE[size] || LOGO_ORDER_BY_SIZE.md
  const paths = entity?.logo_paths
  const candidates = []

  if (paths && typeof paths === 'object') {
    for (const variant of order) {
      const path = paths[variant]
      if (path && !excludeSet.has(path) && !candidates.includes(path)) {
        candidates.push(path)
      }
    }
    for (const variant of LOGO_VARIANTS) {
      const path = paths[variant]
      if (path && !excludeSet.has(path) && !candidates.includes(path)) {
        candidates.push(path)
      }
    }
  }

  const fallback = getMainLogoPath(entity)
  if (fallback && !excludeSet.has(fallback) && !candidates.includes(fallback)) {
    candidates.push(fallback)
  }

  return candidates
}

/**
 * First available logo path for size, excluding already-used paths.
 */
export function pickLogoPath(entity, size = 'md', options = {}) {
  const candidates = listLogoPathCandidates(entity, size, options.exclude)
  if (candidates.length) {
    return candidates[0]
  }
  return getMainLogoPath(entity)
}

/**
 * Full ordered list of logo URLs to try on image error.
 */
export function buildLogoAttemptChain(entity, size = 'md', preferredPath = null, options = {}) {
  if (options.locked && preferredPath) {
    return [preferredPath]
  }

  const chain = []
  const allowed = new Set(Object.values(entity?.logo_paths || {}).filter(Boolean))

  function add(path) {
    if (!path || chain.includes(path)) {
      return
    }
    if (allowed.size > 0 && !allowed.has(path)) {
      return
    }
    chain.push(path)
  }

  add(preferredPath)

  for (const path of listLogoPathCandidates(entity, size)) {
    add(path)
  }

  add(getMainLogoPath(entity))

  return chain
}

/**
 * Second-choice logo path different from the primary.
 */
export function pickAlternateLogoPath(entity, size = 'md', primaryPath = null) {
  const exclude = primaryPath ? [primaryPath] : []
  return pickLogoPath(entity, size, { exclude })
}

/**
 * Base URL for static assets (logos, loading.png).
 */
export function getBackendOrigin() {
  const staticOrigin = import.meta.env.VITE_STATIC_ORIGIN?.replace(/\/$/, '')
  if (staticOrigin) {
    return staticOrigin
  }

  const apiBase = import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '')
  if (apiBase) {
    try {
      return new URL(apiBase, window.location.origin).origin
    } catch {
      // fall through
    }
  }

  if (import.meta.env.DEV) {
    return 'http://127.0.0.1:8000'
  }

  return window.location.origin
}

export const LOADING_LOGO_PATH = '/loading.png'

/**
 * Encode a static asset path for use in a URL (e.g. `the_euro™.png`).
 */
export function encodeAssetPath(path) {
  if (!path) {
    return null
  }

  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  return encodeURI(normalizedPath)
}

/**
 * Turn a relative static path into a full fetchable URL.
 */
export function resolveAssetUrl(path) {
  if (!path) {
    return null
  }

  if (/^https?:\/\//i.test(path)) {
    return path
  }

  return `${getBackendOrigin()}${encodeAssetPath(path)}`
}

/**
 * Sort an array of objects by a date field ascending or descending.
 */
export function sortByDate(items = [], selector = (item) => item?.date, direction = 'asc') {
  const multiplier = direction === 'desc' ? -1 : 1

  return [...items].sort((left, right) => {
    const leftValue = new Date(selector(left)).getTime()
    const rightValue = new Date(selector(right)).getTime()
    return (leftValue - rightValue) * multiplier
  })
}

/**
 * Group array items into a plain object keyed by a selector.
 */
export function groupBy(items = [], keySelector) {
  return items.reduce((accumulator, item) => {
    const key = keySelector(item)
    if (!accumulator[key]) {
      accumulator[key] = []
    }
    accumulator[key].push(item)
    return accumulator
  }, {})
}

/**
 * Alias for formatWordsLabel.
 */
export function toLabel(value) {
  return formatWordsLabel(value)
}

const SKILL_LABELS = {
  field_range: 'Range',
}

/**
 * Scouting-grade label. Range is stored as field_range so it is not a Python builtin.
 */
export function skillLabel(value) {
  return SKILL_LABELS[value] || toLabel(value)
}

/**
 * True if position is SP, RP, or CL.
 */
export function isPitcher(position) {
  return ['SP', 'RP', 'CL'].includes(position)
}

/**
 * True when the player is flagged as a two-way (hit + pitch) athlete.
 */
export function isTwoWayPlayer(playerOrFlag) {
  if (playerOrFlag && typeof playerOrFlag === 'object') {
    return Boolean(playerOrFlag.is_two_way)
  }
  return Boolean(playerOrFlag)
}
