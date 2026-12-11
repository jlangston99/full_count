/*
 * FILE GUIDE — csvExport.js
 * What this is: Client-side CSV serialization and download helpers (SIM-506).
 * What the user sees: Spreadsheet-safe CSV downloads from Standings / Leaderboards.
 * API endpoints: None — export is fully client-side from already-loaded table data.
 */

import { formatRecord, formatWinPct } from './format.js'
import {
  BATTING_STATS,
  PITCHING_ASC_STATS,
  PITCHING_STATS,
  formatLeaderStat,
  sortLeaders,
} from './leaderboards.js'
import { formatClubNameWithSpot, groupStandingsRows } from './standings.js'

const FORMULA_PREFIX_RE = /^\s*[=+\-@]/

/**
 * Coerce a cell to text and neutralize spreadsheet formula injection.
 * Prefixes a leading apostrophe when the first non-whitespace char is = + - or @.
 */
export function sanitizeCsvCell(value) {
  if (value === null || value === undefined) {
    return ''
  }
  let text = typeof value === 'string' ? value : String(value)
  if (FORMULA_PREFIX_RE.test(text)) {
    text = `'${text}`
  }
  return text
}

/**
 * Escape one CSV field (quotes, commas, CR/LF) after formula sanitization.
 */
export function escapeCsvCell(value) {
  const text = sanitizeCsvCell(value)
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`
  }
  return text
}

/**
 * Serialize header + data rows to a CSV string (no BOM).
 * `rows` may be arrays aligned to `headers`, or objects keyed by header.
 */
export function rowsToCsv(headers = [], rows = []) {
  const headerLine = headers.map((header) => escapeCsvCell(header)).join(',')
  const body = rows.map((row) => {
    if (Array.isArray(row)) {
      return headers.map((_, index) => escapeCsvCell(row[index])).join(',')
    }
    return headers.map((header) => escapeCsvCell(row?.[header])).join(',')
  })
  return [headerLine, ...body].join('\r\n')
}

/**
 * Build a spreadsheet-friendly `.csv` filename from descriptive parts.
 */
export function buildCsvFilename(parts = []) {
  const slug = parts
    .filter((part) => part != null && String(part).trim() !== '')
    .map((part) =>
      String(part)
        .trim()
        .replace(/[^\w.-]+/g, '-')
        .replace(/-+/g, '-')
        .replace(/^-+|-+$/g, ''),
    )
    .filter(Boolean)
    .join('-')
  return `${slug || 'export'}.csv`
}

/**
 * Trigger a local UTF-8 CSV download (BOM for Excel). No network request.
 */
export function downloadCsvText(csvText, filename) {
  const blob = new Blob([`\uFEFF${csvText}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename || 'export.csv'
  anchor.rel = 'noopener'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

function formatGamesBack(value) {
  if (value == null || value === 0) {
    return '—'
  }
  return String(value)
}

function formatRunDiff(value) {
  if (value == null || value === '') {
    return '—'
  }
  const number = Number(value)
  if (!Number.isFinite(number)) {
    return String(value)
  }
  return number > 0 ? `+${number}` : String(number)
}

/**
 * Flatten the active standings grouping into CSV headers + row arrays.
 * Skips the logo column; keeps the visible filter/sort group context.
 */
export function buildStandingsCsvTable({
  rows = [],
  groupMode = 'league',
  scopedToLeague = false,
  groupOptions = {},
} = {}) {
  const groups = groupStandingsRows(rows, groupMode, {
    ...groupOptions,
    scopedToLeague,
  })
  const hasDivisionRecord = rows.some((row) => row.division_record)
  const headers = [
    'Group',
    'Abbr',
    'Club name',
    'Club nickname',
    'W-L',
    'Win%',
    'GB',
    'Power',
    'Pwr#',
    'R',
    'RA',
    'RDiff',
  ]
  if (hasDivisionRecord) {
    headers.push('DIV')
  }

  const dataRows = []
  for (const group of groups) {
    const groupLabel = group.key || 'Standings'
    for (const row of group.rows || []) {
      const values = [
        groupLabel,
        row.abbreviation || '',
        formatClubNameWithSpot(row),
        row.nick_name || '',
        formatRecord(row.wins, row.losses),
        formatWinPct(row),
        formatGamesBack(row.games_back),
        row.power_rating != null ? String(Math.round(row.power_rating)) : '—',
        row.power_rank != null ? String(row.power_rank) : '—',
        row.runs_scored != null ? String(row.runs_scored) : '—',
        row.runs_allowed != null ? String(row.runs_allowed) : '—',
        formatRunDiff(row.run_diff),
      ]
      if (hasDivisionRecord) {
        values.push(
          row.division_record
            ? formatRecord(row.division_record.wins, row.division_record.losses)
            : '—',
        )
      }
      dataRows.push(values)
    }
  }

  return { headers, rows: dataRows }
}

/**
 * CSV table for currently displayed leaderboard boards (visible count per stat).
 */
export function buildLeaderboardsCsvTable({
  battingRows = [],
  pitchingRows = [],
  visibleByStat = {},
} = {}) {
  const headers = ['Side', 'Stat', 'Rank', 'Player', 'Team', 'Value']
  const dataRows = []

  function appendSide(sideLabel, sideKey, catalog, sourceRows) {
    for (const statDef of catalog) {
      const ascending = Boolean(statDef.ascending) || PITCHING_ASC_STATS.has(statDef.value)
      const visibleCount = visibleByStat[`${sideKey}-${statDef.value}`] || 10
      const ranked = sortLeaders(sourceRows, statDef.value, ascending).slice(0, visibleCount)
      ranked.forEach((row, index) => {
        const team = row.team
        dataRows.push([
          sideLabel,
          statDef.label,
          String(index + 1),
          row.player_name || '',
          team?.abbreviation || team?.name || '',
          formatLeaderStat(row[statDef.value], statDef.digits),
        ])
      })
    }
  }

  appendSide('Hitting', 'batting', BATTING_STATS, battingRows)
  appendSide('Pitching', 'pitching', PITCHING_STATS, pitchingRows)

  return { headers, rows: dataRows }
}

/**
 * Season fragment for filenames (single year or sorted multi-year range).
 */
export function seasonFilenamePart(seasons) {
  if (Array.isArray(seasons)) {
    const years = [...new Set(seasons.map((year) => Number(year)).filter((year) => Number.isFinite(year)))].sort(
      (left, right) => left - right,
    )
    if (!years.length) {
      return null
    }
    if (years.length === 1) {
      return String(years[0])
    }
    return `${years[0]}-${years[years.length - 1]}`
  }
  if (seasons == null || seasons === '') {
    return null
  }
  return String(seasons)
}
