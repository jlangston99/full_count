/*
 * FILE GUIDE — TournamentHostFields.jsx
 * What this is: Commissioner host nation / ballpark picker for a tournament edition.
 * What the user sees: Ordered co-host rows (nation, optional park, optional stage); Clear vs Advance for the next edition.
 * API endpoints: GET /api/nations, GET /api/parks?country=&q=
 */
import { useEffect, useMemo, useState } from 'react'

import { ActionButton, Field, SearchableSelect, SelectInput, StatusBanner } from './AuthoringKit.jsx'
import { useJson } from '../lib/api.js'
import { useDebouncedValue } from '../lib/useDebouncedValue.js'
import { cleanText, optionalInteger } from '../lib/tournamentAuthoring.js'
import {
  EMPTY_HOST_SITE,
  defaultHostRecurrence,
  hostSitesPropKey,
  normalizeHostSites,
  serializeHostSites,
} from '../lib/tournamentHostSites.js'

const EMPTY_SITE = EMPTY_HOST_SITE

function HostSiteRow({
  index,
  site,
  nationOptions,
  nationById,
  hostPool,
  stageOptions,
  usesHomeBallparks,
  disabled,
  canRemove,
  onChange,
  onRemove,
}) {
  const [parkSearch, setParkSearch] = useState('')
  const debouncedParkSearch = useDebouncedValue(parkSearch, 250)

  const selectedNation = nationById.get(String(site.nation_id || '')) || null
  const nationCountry = selectedNation?.name || ''

  const parksPath = useMemo(() => {
    if (usesHomeBallparks) {
      return null
    }
    const params = new URLSearchParams()
    if (nationCountry) {
      params.set('country', nationCountry)
    }
    const needle = debouncedParkSearch.trim()
    if (needle.length >= 1) {
      params.set('q', needle)
    }
    params.set('limit', '80')
    if (!nationCountry && needle.length < 2) {
      return null
    }
    return `/api/parks?${params.toString()}`
  }, [usesHomeBallparks, nationCountry, debouncedParkSearch])

  const parksQuery = useJson(parksPath)

  const parkOptions = useMemo(() => {
    const fromApi = (parksQuery.data || []).map((park) => ({
      value: String(park.id),
      label: park.label || `${park.name} — ${park.city}, ${park.country}`,
      country: park.country,
    }))
    const seen = new Set(fromApi.map((row) => row.value))
    const fromPool = []
    for (const entry of hostPool || []) {
      const city = cleanText(entry.city)
      const country = cleanText(entry.country)
      if (!city || !country) continue
      const match = (parksQuery.data || []).find(
        (park) => park.city === city && park.country === country,
      )
      if (match && !seen.has(String(match.id))) {
        seen.add(String(match.id))
        fromPool.push({
          value: String(match.id),
          label: `${match.name} — ${match.city}, ${match.country} (host pool)`,
          country: match.country,
        })
      }
    }
    return [...fromPool, ...fromApi]
  }, [parksQuery.data, hostPool])

  const updateSite = (patch) => {
    onChange(index, { ...site, ...patch })
  }

  return (
    <div className="border border-rule bg-paper-raised p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">
          Host site {index + 1}
        </p>
        {canRemove ? (
          <ActionButton type="button" onClick={() => onRemove(index)} disabled={disabled}>
            Remove
          </ActionButton>
        ) : null}
      </div>
      <div className="grid gap-4 xl:grid-cols-3">
        <Field
          label="Host nation"
          hint="Optional — country hosting at this site"
        >
          <SearchableSelect
            value={site.nation_id ? String(site.nation_id) : ''}
            onChange={(value) => {
              const next = { ...site, nation_id: value || '' }
              if (value && site.ballpark_id) {
                const park = parkOptions.find((option) => option.value === String(site.ballpark_id))
                const nation = nationById.get(String(value))
                if (park?.country && nation?.name && park.country !== nation.name) {
                  next.ballpark_id = ''
                }
              }
              onChange(index, next)
            }}
            options={nationOptions}
            placeholder="Search nations…"
            disabled={disabled}
          />
        </Field>
        <Field
          label="Host ballpark"
          hint="Optional — games at this site use this park's factors when set"
        >
          <SearchableSelect
            value={site.ballpark_id ? String(site.ballpark_id) : ''}
            onChange={(value, option) => {
              const patch = { ballpark_id: value || '' }
              if (value && option?.country && !site.nation_id) {
                const nations = nationById
                for (const [id, nation] of nations.entries()) {
                  if (nation.name === option.country) {
                    patch.nation_id = id
                    break
                  }
                }
              }
              updateSite(patch)
            }}
            options={parkOptions}
            placeholder={nationCountry ? 'Search parks in host nation…' : 'Type at least 2 letters to search parks…'}
            disabled={disabled}
            onQueryChange={setParkSearch}
          />
        </Field>
        <Field
          label="Stage"
          hint="Tagged rows play only that stage. All stages covers every stage without a specific host."
        >
          <SelectInput
            value={site.stage_scope === 'stage' ? String(site.stage_number || '') : (site.stage_scope || '')}
            disabled={disabled}
            onChange={(event) => {
              const value = event.target.value
              if (value === 'all') {
                onChange(index, { ...site, stage_scope: 'all', stage_number: '' })
                return
              }
              if (!value) {
                onChange(index, { ...site, stage_scope: '', stage_number: '' })
                return
              }
              onChange(index, { ...site, stage_scope: 'stage', stage_number: value })
            }}
          >
            <option value="">Rotate (any stage)</option>
            <option value="all">All stages</option>
            {stageOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </SelectInput>
        </Field>
      </div>
    </div>
  )
}

/**
 * Host nation + ballpark fields for Create/Edit tournament (multi-site co-host list).
 */
export function TournamentHostFields({
  hostSites = [],
  hostPool = [],
  stages = [],
  usesHomeBallparks = false,
  conflictWarning = null,
  isRecurring = false,
  hostRecurrence = '',
  abbreviation = '',
  onHostSitesChange,
  onHostRecurrenceChange,
  disabled = false,
}) {
  const nationsQuery = useJson('/api/nations')
  const propRows = useMemo(() => normalizeHostSites(hostSites), [hostSites])
  const propKey = useMemo(() => hostSitesPropKey(hostSites), [hostSites])
  const [draftRows, setDraftRows] = useState(null)

  useEffect(() => {
    setDraftRows(null)
  }, [propKey])

  const rows = draftRows ?? propRows

  const nationById = useMemo(() => {
    const map = new Map()
    for (const nation of nationsQuery.data || []) {
      map.set(String(nation.id), nation)
    }
    return map
  }, [nationsQuery.data])

  const stageOptions = useMemo(
    () => (stages || [])
      .map((stage, index) => {
        const number = optionalInteger(stage?.stage_number) ?? index + 1
        const name = cleanText(stage?.name)
        return {
          value: String(number),
          label: name ? `Stage ${number}: ${name}` : `Stage ${number}`,
        }
      }),
    [stages],
  )

  const nationOptions = useMemo(() => {
    const list = nationsQuery.data || []
    return list
      .map((nation) => {
        if (!nation?.id || !nation?.name) return null
        const abbr = nation.abbreviation || ''
        return {
          value: String(nation.id),
          label: abbr ? `${nation.name} (${abbr})` : nation.name,
        }
      })
      .filter(Boolean)
      .sort((a, b) => a.label.localeCompare(b.label))
  }, [nationsQuery.data])

  const emitSites = (nextRows) => {
    onHostSitesChange(serializeHostSites(nextRows))
  }

  const handleRowChange = (index, nextSite) => {
    const nextRows = rows.map((row, rowIndex) => (rowIndex === index ? nextSite : row))
    setDraftRows(nextRows)
    emitSites(nextRows)
  }

  const handleRemove = (index) => {
    const nextRows = rows.filter((_, rowIndex) => rowIndex !== index)
    setDraftRows(nextRows.length > 0 ? nextRows : null)
    emitSites(nextRows)
  }

  const handleAdd = () => {
    setDraftRows([...rows, { ...EMPTY_SITE }])
  }

  const filledCount = rows.filter(
    (row) => optionalInteger(row.nation_id) != null || optionalInteger(row.ballpark_id) != null,
  ).length

  if (usesHomeBallparks) {
    return (
      <StatusBanner
        tone="info"
        title="Home ballparks"
        message="This series uses each club's home stadium. Neutral host selection does not apply."
      />
    )
  }

  return (
    <div className="space-y-4">
      <div className="space-y-3">
        {rows.length === 0 ? (
          <p className="text-xs text-ink-muted">
            No hosted sites for this edition. Games use the rotating host-city pool when the series has one.
          </p>
        ) : null}
        {rows.map((site, index) => (
          <HostSiteRow
            key={`host-site-${index}`}
            index={index}
            site={site}
            nationOptions={nationOptions}
            nationById={nationById}
            hostPool={hostPool}
            stageOptions={stageOptions}
            usesHomeBallparks={usesHomeBallparks}
            disabled={disabled}
            canRemove
            onChange={handleRowChange}
            onRemove={handleRemove}
          />
        ))}
      </div>
      <ActionButton type="button" onClick={handleAdd} disabled={disabled}>
        Add host site
      </ActionButton>
      {isRecurring ? (
        <Field
          label="Next edition hosts"
          hint="Clear starts the next edition empty. Advance fills it from the next cities in the host pool."
        >
          <SelectInput
            value={hostRecurrence || defaultHostRecurrence(abbreviation)}
            disabled={disabled}
            onChange={(event) => onHostRecurrenceChange?.(event.target.value)}
          >
            <option value="clear">Clear — next edition starts without hosts</option>
            <option value="advance">Advance — next edition takes the next host cities</option>
          </SelectInput>
        </Field>
      ) : null}
      {conflictWarning ? (
        <StatusBanner tone="warning" title="Calendar conflict" message={conflictWarning} />
      ) : null}
      {filledCount > 0 && !conflictWarning ? (
        <p className="text-xs text-ink-muted">
          {rows.some((row) => row.stage_scope === 'stage' || row.stage_scope === 'all')
            ? 'Tagged hosts cover that stage. Untagged hosts still rotate per game when a stage has no host.'
            : filledCount > 1
              ? 'Games rotate among selected parks. Bracket and schedule rows show each game site.'
              : 'Bracket and schedule rows will show this site.'}{' '}
          {isRecurring && (hostRecurrence || defaultHostRecurrence(abbreviation)) === 'advance'
            ? 'The next edition advances to the next cities in the host pool.'
            : 'The next edition starts without hosts so you can pick a new set.'}
        </p>
      ) : null}
    </div>
  )
}

export default TournamentHostFields
