/*
 * FILE GUIDE — ClubEntrantsPanel.jsx
 * What this is: Club team entry configuration for tournament authoring.
 * What the user sees: Standings rules vs manual team pick vs custom JSON.
 * API endpoints: None
 */
// --- Section: Imports ---
import { useMemo } from 'react'

import { Panel } from './AppSection.jsx'
import {
  ActionButton,
  Field,
  FieldGrid,
  HelpCallout,
  HelpFieldGuide,
  HelpPanel,
  HelpText,
  SelectInput,
  StatusBanner,
  TextAreaInput,
} from './AuthoringKit.jsx'
import { EntryRuleFields } from './EntryRuleFields.jsx'
import {
  clubEntryModeOptions,
  cleanText,
  isLeagueSourcedType,
  optionalInteger,
} from '../lib/tournamentAuthoring.js'


// --- Section: Constants ---
const seedingOrderOptions = [
  { value: 'rule_order', label: 'Winners above wildcards (default)' },
  { value: 'league_standing', label: 'By league standing (wildcards may rank above winners)' },
  { value: 'division_standing', label: 'Division standing' },
]

const seedingBracketOptions = [{ value: 'standard', label: 'Standard (1 vs N, 2 vs N-1, …)' }]

/**
 * Group Teams By League.
 */
function groupTeamsByLeague(teams) {
  const groups = new Map()
  for (const team of teams) {
    const key = team.league_name || team.league?.name || 'Other'
    if (!groups.has(key)) {
      groups.set(key, [])
    }
    groups.get(key).push(team)
  }
  return [...groups.entries()].sort(([left], [right]) => left.localeCompare(right))
}

/**
 * React component: Club Entrants Panel.
 */
export function ClubEntrantsPanel({
  id,
  tournamentType,
  mode,
  onModeChange,
  leagues = [],
  teams = [],
  leagueId,
  attachedLeagueIds = [],
  onToggleAttachedLeague,
  entryRules,
  onAddEntryRule,
  onUpdateEntryRule,
  onRemoveEntryRule,
  seeding,
  onUpdateSeeding,
  selectedTeamIds,
  onChangeSelectedTeamIds,
  customConfigText,
  onCustomConfigTextChange,
  leagueStructure,
  leagueStructureLoading,
  isMultiLeague,
  attachedLeagues,
  onAttachAmericasLeagues,
  onLeagueIdChange,
}) {
  const modeLocked = isLeagueSourcedType(tournamentType)
  const effectiveMode = modeLocked ? 'standings' : mode
  const teamGroups = useMemo(() => groupTeamsByLeague(teams), [teams])

  function toggleTeam(teamId, checked) {
    const entryId = String(teamId)
    if (checked) {
      onChangeSelectedTeamIds(
        selectedTeamIds.includes(entryId) ? selectedTeamIds : [...selectedTeamIds, entryId],
      )
      return
    }
    onChangeSelectedTeamIds(selectedTeamIds.filter((entry) => entry !== entryId))
  }

  function selectLeagueTeams(leagueName) {
    const ids = teams.filter((team) => (team.league_name || team.league?.name) === leagueName).map((team) => String(team.id))
    onChangeSelectedTeamIds([...new Set([...selectedTeamIds, ...ids])])
  }

  return (
    <Panel
      id={id}
      title="Club Entrants"
      subtitle={
        isMultiLeague
          ? 'Choose how club teams enter this tournament — standings rules or manual selection.'
          : 'Choose how club teams enter — from league standings or a hand-picked list.'
      }
      action={
        effectiveMode === 'standings' ? (
          <ActionButton type="button" onClick={onAddEntryRule}>
            Add rule
          </ActionButton>
        ) : null
      }
    >
      <HelpPanel
        title="How club entrants work"
        summary="Unlike national teams (picked by nation), club teams come from leagues. Pick the method that matches your tournament."
      >
        <HelpFieldGuide
          fields={[
            {
              label: 'From league standings',
              required: false,
              description: 'Rules read live league records when the calendar hits this phase — same as postseason playoffs.',
              example: 'Top 2 from each division + 2 wildcards',
            },
            {
              label: 'Pick specific teams',
              required: false,
              description: 'Fixed invite list stored in entry_config.team_ids — assembled when the phase begins.',
              example: 'team_ids: [12, 45, 78]',
            },
          ]}
        />
        <HelpCallout tone="accent" title="Postseason tournaments use standings rules">
          Postseason I and II require league entrant rules — who gets invited from current standings when the event starts.
        </HelpCallout>
      </HelpPanel>

      {!modeLocked ? (
        <div className="mt-4">
          <Field
            label="Entry method"
            hint="Standings, hand-picked list, or custom JSON"
            tip="Standings: invite from live league tables when the event starts. Pick teams: a fixed invite list. Custom: advanced JSON for special draw rules."
          >
            <SelectInput value={effectiveMode} onChange={(event) => onModeChange(event.target.value)}>
              {clubEntryModeOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </SelectInput>
          </Field>
        </div>
      ) : null}

      {effectiveMode === 'standings' ? (
        <div className="mt-4 space-y-4">
          {(isSingleLeaguePicker(tournamentType) || !isMultiLeague) ? (
            <Field
              label="League"
              hint={isSingleLeaguePicker(tournamentType) ? 'Required for Postseason I' : 'Optional default'}
              tip={
                isSingleLeaguePicker(tournamentType)
                  ? 'Postseason I needs one home league so division and subleague pickers know where to read standings.'
                  : 'Default league for entrant rules. Leave blank only if every rule will name its own league later.'
              }
            >
              <SelectInput value={leagueId} onChange={(event) => onLeagueIdChange(event.target.value)}>
                <option value="">Select league</option>
                {leagues.map((league) => (
                  <option key={league.id} value={league.id}>
                    {league.name}
                  </option>
                ))}
              </SelectInput>
            </Field>
          ) : null}

          {isMultiLeague ? (
            <Field
              label="Attached leagues"
              hint="Each rule picks one of these"
              tip="Check every league that can send clubs. Then each entrant rule chooses which attached league it reads."
            >
              <div className="space-y-2 border border-rule bg-paper-deep/40 p-4">
                {onAttachAmericasLeagues ? (
                  <div className="mb-2">
                    <ActionButton type="button" onClick={onAttachAmericasLeagues}>
                      Attach all Americas leagues
                    </ActionButton>
                  </div>
                ) : null}
                {leagues.length ? (
                  leagues.map((league) => (
                    <label key={league.id} className="flex items-center gap-3 text-sm text-ink">
                      <input
                        type="checkbox"
                        className="h-4 w-4 rounded border-rule-strong bg-transparent"
                        checked={attachedLeagueIds.includes(String(league.id))}
                        onChange={(event) => onToggleAttachedLeague(league.id, event.target.checked)}
                      />
                      <span>
                        {league.name}
                        {league.region ? (
                          <span className="text-ink-faint"> ({league.region})</span>
                        ) : null}
                      </span>
                    </label>
                  ))
                ) : (
                  <HelpText>No leagues loaded yet.</HelpText>
                )}
              </div>
            </Field>
          ) : null}

          {!isMultiLeague && !optionalInteger(leagueId) && isSingleLeaguePicker(tournamentType) ? (
            <StatusBanner tone="info" title="Select a league first" message="Choose the associated league to load divisions and subleagues for scope pickers." />
          ) : null}
          {isMultiLeague && !attachedLeagueIds.length ? (
            <StatusBanner tone="info" title="Attach leagues first" message="Select one or more leagues, then add entrant rules with a league on each row." />
          ) : null}
          {!isMultiLeague && optionalInteger(leagueId) && leagueStructureLoading ? (
            <HelpText>Loading league structure…</HelpText>
          ) : null}

          {entryRules.map((rule, index) => (
            <EntryRuleFields
              key={rule.id}
              rule={rule}
              index={index}
              isMultiLeague={isMultiLeague}
              attachedLeagues={attachedLeagues}
              leagueStructure={leagueStructure}
              leagueStructureLoading={leagueStructureLoading}
              onUpdate={onUpdateEntryRule}
              onRemove={onRemoveEntryRule}
            />
          ))}

          <FieldGrid columns={2}>
            <Field
              label="Seeding order"
              hint="How invitees are numbered"
              tip="Winners-first keeps division/subleague champs above wildcards. League standing re-ranks every invitee by overall record (a wildcard can seed above a champ)."
            >
              <SelectInput value={seeding.order} onChange={(event) => onUpdateSeeding('order', event.target.value)}>
                {seedingOrderOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field
              label="Bracket layout"
              hint="Pairing style"
              tip="Preferred first-round pairing for bracket stages. Standard is 1 vs last, 2 vs second-last, and so on."
            >
              <SelectInput value={seeding.bracket} onChange={(event) => onUpdateSeeding('bracket', event.target.value)}>
                {seedingBracketOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </SelectInput>
            </Field>
          </FieldGrid>
        </div>
      ) : null}

      {effectiveMode === 'manual' ? (
        <div className="mt-4 space-y-4">
          <HelpText>Select the club teams that should enter when this tournament&apos;s phase begins.</HelpText>
          {teamGroups.length ? (
            teamGroups.map(([leagueName, leagueTeams]) => (
              <div key={leagueName} className="space-y-2 border border-rule bg-paper-deep/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted">{leagueName}</p>
                  <ActionButton type="button" onClick={() => selectLeagueTeams(leagueName)}>
                    Select all in league
                  </ActionButton>
                </div>
                <div className="space-y-2">
                  {leagueTeams.map((team) => (
                    <label key={team.id} className="flex items-center gap-3 text-sm text-ink">
                      <input
                        type="checkbox"
                        className="h-4 w-4 rounded border-rule-strong bg-transparent"
                        checked={selectedTeamIds.includes(String(team.id))}
                        onChange={(event) => toggleTeam(team.id, event.target.checked)}
                      />
                      {team.name} {team.nick_name ? team.nick_name : ''}
                      {team.abbreviation ? ` (${team.abbreviation})` : ''}
                    </label>
                  ))}
                </div>
              </div>
            ))
          ) : (
            <HelpText>No club teams loaded yet.</HelpText>
          )}
        </div>
      ) : null}

      {effectiveMode === 'custom' ? (
        <div className="mt-4">
          <Field
            label="Entry config JSON"
            hint="Advanced"
            tip="Raw entry_config for special draws or scripts. Prefer standings rules or a hand-picked list unless you need custom JSON."
          >
            <TextAreaInput rows={12} value={customConfigText} onChange={(event) => onCustomConfigTextChange(event.target.value)} />
          </Field>
        </div>
      ) : null}
    </Panel>
  )
}

/**
 * Is Single League Picker.
 */
function isSingleLeaguePicker(type) {
  const value = cleanText(type)
  return value === 'postseason' || value === 'postseason_i'
}

