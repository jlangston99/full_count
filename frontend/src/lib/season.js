/*
 * FILE GUIDE — season.js
 * What this is: Hook to read/write the selected season year from the URL query string.
 * What the user sees: Season dropdowns stay in sync with ?season= in the address bar.
 * API endpoints: GET /api/season/state, /api/results/latest, /api/season/years
 */
// --- Section: Imports ---
import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'

import { useJson } from './api.js'
import { SIM_EPOCH_YEAR } from './format.js'


// --- Section: Constants ---
const FALLBACK_SEASON = SIM_EPOCH_YEAR

/** Drop fictional pre-epoch years from season pickers (baseball starts at 2000). */
export function filterInWorldSeasons(years) {
  return (Array.isArray(years) ? years : [])
    .map((year) => Number(year))
    .filter((year) => Number.isFinite(year) && year >= SIM_EPOCH_YEAR)
}

/**
 * True when the page is showing a past season, not the live sim clock year.
 * URL/view changes only — never mutates CurrentSeasonState.
 */
export function isHistoricalSeason(viewSeason, liveSeason) {
  const view = Number(viewSeason)
  const live = Number(liveSeason)
  return Boolean(view && live && !Number.isNaN(view) && !Number.isNaN(live) && view !== live)
}

/**
 * League detail path, optionally pinned to a season via ?season= (History handoff).
 */
export function leagueDetailPath(leagueId, season = null) {
  if (leagueId == null || leagueId === '') {
    return null
  }
  const base = `/leagues/${leagueId}`
  if (season == null || season === '') {
    return base
  }
  const year = Number(season)
  if (Number.isNaN(year)) {
    return base
  }
  return `${base}?season=${year}`
}

/**
 * Update search params for a season picker without touching the live clock.
 * Selecting the live season clears ?season= so sim-loop nav stays the default.
 */
export function nextSeasonSearchParams(searchParams, selectedSeason, liveSeason = null) {
  const next = new URLSearchParams(searchParams)
  const selected = Number(selectedSeason)
  const live = liveSeason == null || liveSeason === '' ? null : Number(liveSeason)

  if (!selected || Number.isNaN(selected)) {
    next.delete('season')
    return next
  }

  if (live != null && !Number.isNaN(live) && selected === live) {
    next.delete('season')
    return next
  }

  next.set('season', String(selected))
  return next
}

/**
 * Hook managing ?season= query param and available years.
 */
export function useSeasonSelection() {
  const [searchParams, setSearchParams] = useSearchParams()
  const seasonState = useJson('/api/season/state')
  const latest = useJson('/api/results/latest')
  const years = useJson('/api/season/years')

  const season = useMemo(() => {
    const raw = searchParams.get('season')
    if (raw !== null && raw !== '') {
      const requested = Number(raw)
      if (!Number.isNaN(requested)) {
        return requested
      }
    }
    return seasonState.data?.season || latest.data?.season || FALLBACK_SEASON
  }, [latest.data, searchParams, seasonState.data])

  const availableYears = useMemo(() => {
    const merged = new Set(filterInWorldSeasons(years.data))
    const current = seasonState.data?.season || latest.data?.season || FALLBACK_SEASON
    if (Number(current) >= SIM_EPOCH_YEAR) {
      merged.add(Number(current))
    }

    const raw = searchParams.get('season')
    if (raw !== null && raw !== '') {
      const requested = Number(raw)
      if (!Number.isNaN(requested) && requested >= SIM_EPOCH_YEAR) {
        // Plain: keep user-typed season in dropdown even if not in years API yet
        merged.add(requested)
      }
    }

    if (!merged.size) {
      merged.add(Number(current) >= SIM_EPOCH_YEAR ? Number(current) : FALLBACK_SEASON)
    }

    return [...merged].sort((a, b) => b - a)
  }, [years.data, seasonState.data, latest.data, searchParams])

  function setSeason(value) {
    const next = new URLSearchParams(searchParams)
    if (value) {
      next.set('season', String(value))
    } else {
      next.delete('season')
    }
    setSearchParams(next)
  }

  return {
    season,
    setSeason,
    availableYears,
    seasonState,
    latest,
    years,
  }
}
