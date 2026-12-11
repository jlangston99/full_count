/*
 * FILE GUIDE — NationalEntrantsPanel.jsx
 * What this is: National team entry configuration for international tournaments.
 * What the user sees: Dual lists (unselected | selected) + region picker for Create/Edit Tournament.
 * API endpoints: GET /api/regions/custom, GET /api/regions (region catalog for picker)
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'

import { Panel } from './AppSection.jsx'
import { ActionButton, Field, HelpPanel, HelpText, SelectInput, StatusBanner } from './AuthoringKit.jsx'
import { useJson } from '../lib/api.js'
import {
  buildNationRankingRegionOptions,
  filterNationsByRankingRegion,
  formatLeagueRegionLabel,
  groupNationsByLeagueRegion,
} from '../lib/nations.js'

/**
 * One scrollable column in the dual-list picker.
 */
function NationListColumn({ title, count, emptyLabel, groups, onPickNation, pickLabel }) {
  return (
    <div className="flex min-h-0 flex-col border border-rule bg-paper-deep/40">
      <div className="flex items-center justify-between gap-2 border-b border-rule px-4 py-3">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted">{title}</p>
        <span className="text-xs text-ink-faint">{count}</span>
      </div>
      <div className="max-h-[28rem] space-y-3 overflow-y-auto p-3">
        {groups.length ? (
          groups.map(({ leagueRegion, nations: regionNations }) => (
            <div key={leagueRegion || 'other'} className="space-y-1">
              <p className="px-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                {formatLeagueRegionLabel(leagueRegion)}
              </p>
              <ul className="space-y-0.5">
                {regionNations.map((nation) => (
                  <li key={nation.id}>
                    <button
                      type="button"
                      onClick={() => onPickNation(nation.id)}
                      className="flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left text-sm text-ink hover:bg-paper-deep"
                      aria-label={`${pickLabel} ${nation.name}`}
                    >
                      <span>
                        {nation.name}
                        {nation.abbreviation ? ` (${nation.abbreviation})` : ''}
                      </span>
                      <span className="shrink-0 text-xs text-ink-faint">{pickLabel}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))
        ) : (
          <HelpText className="px-1">{emptyLabel}</HelpText>
        )}
      </div>
    </div>
  )
}

/**
 * React component: National Entrants Panel.
 */
export function NationalEntrantsPanel({
  id,
  nations = [],
  selectedNationIds,
  onChange,
  className = '',
}) {
  const customRegions = useJson('/api/regions/custom')
  const regionsCatalog = useJson('/api/regions')
  const [regionPick, setRegionPick] = useState('')
  const [regionFeedback, setRegionFeedback] = useState(null)

  const selectedSet = useMemo(() => new Set(selectedNationIds.map(String)), [selectedNationIds])

  const { unselectedNations, selectedNations } = useMemo(() => {
    const unselected = []
    const selected = []
    for (const nation of nations) {
      if (selectedSet.has(String(nation.id))) {
        selected.push(nation)
      } else {
        unselected.push(nation)
      }
    }
    return { unselectedNations: unselected, selectedNations: selected }
  }, [nations, selectedSet])

  const unselectedGroups = useMemo(
    () => groupNationsByLeagueRegion(unselectedNations),
    [unselectedNations],
  )
  const selectedGroups = useMemo(
    () => groupNationsByLeagueRegion(selectedNations),
    [selectedNations],
  )

  const regionOptions = useMemo(
    () => buildNationRankingRegionOptions(customRegions.data || [], regionsCatalog.data || []),
    [customRegions.data, regionsCatalog.data],
  )

  const regionsLoading = (customRegions.loading || regionsCatalog.loading) && !regionOptions.length
  const regionsFetchFailed = Boolean(customRegions.error || regionsCatalog.error)
  const regionsUnavailable = !regionsLoading && !regionOptions.length

  function retryRegions() {
    customRegions.reload()
    regionsCatalog.reload()
  }

  function selectNation(nationId) {
    const entryId = String(nationId)
    if (selectedSet.has(entryId)) return
    onChange([...selectedNationIds, entryId])
  }

  function deselectNation(nationId) {
    const entryId = String(nationId)
    onChange(selectedNationIds.filter((entry) => entry !== entryId))
  }

  function selectAll() {
    onChange(nations.map((nation) => String(nation.id)))
  }

  function clearAll() {
    onChange([])
  }

  function selectFromRegionCatalog(regionName) {
    if (!regionName) {
      setRegionPick('')
      setRegionFeedback(null)
      return
    }
    const matched = filterNationsByRankingRegion(nations, regionName, regionOptions)
    const ids = matched.map((nation) => String(nation.id))
    onChange([...new Set([...selectedNationIds, ...ids])])
    setRegionFeedback({ region: regionName, count: ids.length })
    // Reset so the same region can be chosen again after Clear / edits.
    setRegionPick('')
  }

  return (
    <Panel
      id={id}
      title="National Entrants"
      subtitle="Move nations from the globe (left) into the entrant list (right). Region picks move matching nations across."
      action={
        <div className="flex flex-wrap gap-2">
          <ActionButton type="button" onClick={selectAll}>Select all</ActionButton>
          <ActionButton type="button" onClick={clearAll}>Clear all</ActionButton>
        </div>
      }
      className={className}
    >
      <HelpPanel
        title="How national entrants work"
        summary="Selected nations become national team shells when this phase starts."
      >
        <HelpText>
          At sim time the engine creates national <span className="text-ink">Team</span> shells and builds lineups from
          each nation&apos;s active club players. Stage 1 group names (if any) split selected nations across pools.
        </HelpText>
      </HelpPanel>

      <div className="mt-4 max-w-md space-y-3">
        {regionsFetchFailed && !regionsLoading ? (
          <StatusBanner
            tone="warning"
            title="Couldn't load custom regions"
            message="Showing the built-in region list. Custom membership may be incomplete until the catalog loads."
          >
            <ActionButton type="button" onClick={retryRegions}>
              Retry
            </ActionButton>
          </StatusBanner>
        ) : null}
        <Field
          label="Move region to selected"
          hint={regionsLoading ? 'Loading…' : regionsFetchFailed ? 'Built-in list' : 'Bulk add'}
          tip="Adds every nation in that region to the selected list. You can still remove individual nations afterward."
        >
          <SelectInput
            value={regionPick}
            disabled={!regionOptions.length || regionsLoading}
            onChange={(event) => selectFromRegionCatalog(event.target.value)}
            aria-label="Move all nations from a region to selected"
          >
            <option value="">
              {regionsLoading
                ? 'Loading regions…'
                : regionOptions.length
                  ? 'Choose a region…'
                  : 'No regions yet'}
            </option>
            {regionOptions.map((region) => (
              <option key={region.name} value={region.name}>
                {region.name}
              </option>
            ))}
          </SelectInput>
        </Field>
        {regionsUnavailable ? (
          <HelpText>No regions yet — create them on Create Regions.</HelpText>
        ) : null}
        {regionFeedback ? (
          <HelpText>
            {regionFeedback.count
              ? `Moved ${regionFeedback.count} nation${regionFeedback.count === 1 ? '' : 's'} from ${regionFeedback.region} to selected.`
              : `No nations found in ${regionFeedback.region}.`}
          </HelpText>
        ) : null}
      </div>

      {nations.length ? (
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <NationListColumn
            title="Unselected"
            count={unselectedNations.length}
            emptyLabel="All nations are selected."
            groups={unselectedGroups}
            onPickNation={selectNation}
            pickLabel="Add"
          />
          <NationListColumn
            title="Selected"
            count={selectedNations.length}
            emptyLabel="No nations selected yet — pick a region or add from the left."
            groups={selectedGroups}
            onPickNation={deselectNation}
            pickLabel="Remove"
          />
        </div>
      ) : (
        <HelpText className="mt-4">No nations loaded yet.</HelpText>
      )}
    </Panel>
  )
}
