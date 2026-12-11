/*
 * FILE GUIDE — EntryRuleFields.jsx
 * What this is: One row of tournament entry rule form fields.
 * What the user sees: League, scope, selection type, and spot count inputs.
 * API endpoints: GET /api/leagues/:id/divisions
 */
// --- Section: Imports ---
import { Field, HelpText, SelectInput, TextInput, ActionButton } from './AuthoringKit.jsx'
import { useJson } from '../lib/api.js'
import { optionalInteger } from '../lib/tournamentAuthoring.js'


// --- Section: Constants ---
const entryScopeOptions = [
  { value: 'league', label: 'Whole league' },
  { value: 'subleague', label: 'Subleague' },
  { value: 'division', label: 'Division' },
]

const entrySelectionOptions = [
  { value: 'top_n', label: 'Top N (direct)' },
  { value: 'wildcard', label: 'Wildcard (after skip)' },
]

/**
 * React component: Entry Rule Fields.
 */
export function EntryRuleFields({
  rule,
  index,
  isMultiLeague,
  attachedLeagues,
  leagueStructure,
  leagueStructureLoading,
  onUpdate,
  onRemove,
}) {
  const ruleLeagueId = optionalInteger(rule.league_id)
  const ruleStructure = useJson(
    isMultiLeague && ruleLeagueId ? `/api/leagues/${ruleLeagueId}/divisions` : null,
    { enabled: Boolean(isMultiLeague && ruleLeagueId) },
  )
  const structure = isMultiLeague ? ruleStructure.data : leagueStructure
  const structureLoading = isMultiLeague ? ruleStructure.loading : leagueStructureLoading

  return (
    <div className="rounded-2xl border border-white/10 bg-white/[0.02] p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-white/60">Rule {index + 1}</p>
        <ActionButton type="button" tone="ghost" onClick={() => onRemove(rule.id)}>
          Remove
        </ActionButton>
      </div>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {isMultiLeague ? (
          <Field
            label="League"
            hint="Required"
            tip="Must be one of the leagues attached above. This rule only reads standings from that league."
          >
            <SelectInput value={rule.league_id} onChange={(event) => onUpdate(rule.id, 'league_id', event.target.value)}>
              <option value="">Select league</option>
              {attachedLeagues.map((league) => (
                <option key={league.id} value={league.id}>
                  {league.name}
                </option>
              ))}
            </SelectInput>
          </Field>
        ) : null}
        <Field
          label="Scope"
          hint="Required"
          tip="Where to read the table from — whole league, one subleague, or one division."
        >
          <SelectInput value={rule.scope} onChange={(event) => onUpdate(rule.id, 'scope', event.target.value)}>
            {entryScopeOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </SelectInput>
        </Field>
        {rule.scope === 'division' ? (
          <Field label="Division" hint="Required" tip="Only clubs in this division count for this rule.">
            <SelectInput value={rule.scope_id} onChange={(event) => onUpdate(rule.id, 'scope_id', event.target.value)}>
              <option value="">Select division</option>
              {(structure?.divisions || []).map((division) => (
                <option key={division.id} value={division.id}>
                  {division.subleague_name ? `${division.subleague_name} — ` : ''}
                  {division.name}
                </option>
              ))}
            </SelectInput>
          </Field>
        ) : null}
        {rule.scope === 'subleague' ? (
          <Field label="Subleague" hint="Required" tip="Only clubs in this subleague count for this rule.">
            <SelectInput value={rule.scope_id} onChange={(event) => onUpdate(rule.id, 'scope_id', event.target.value)}>
              <option value="">Select subleague</option>
              {(structure?.subleagues || []).map((subleague) => (
                <option key={subleague.id} value={subleague.id}>
                  {subleague.name}
                </option>
              ))}
            </SelectInput>
          </Field>
        ) : null}
        <Field
          label="Selection"
          hint="Required"
          tip="Top N takes the best records. Wildcard takes the next-best after skipping clubs already invited."
        >
          <SelectInput value={rule.selection} onChange={(event) => onUpdate(rule.id, 'selection', event.target.value)}>
            {entrySelectionOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </SelectInput>
        </Field>
        <Field label="Spots" hint="Required" tip="How many clubs this rule invites. Example: 2 = top two from the chosen scope.">
          <TextInput
            type="number"
            min="1"
            value={rule.spots}
            onChange={(event) => onUpdate(rule.id, 'spots', event.target.value)}
            placeholder="2"
          />
        </Field>
        {rule.selection === 'wildcard' ? (
          <Field
            label="After (skip first N)"
            hint="Usually already invited"
            tip="Skip this many higher finishers (often already invited by another rule), then take the next spots. Example: after 3 with 2 spots = 4th and 5th."
          >
            <TextInput
              type="number"
              min="0"
              value={rule.after}
              onChange={(event) => onUpdate(rule.id, 'after', event.target.value)}
              placeholder="3"
            />
          </Field>
        ) : null}
      </div>
      {isMultiLeague && rule.league_id && structureLoading ? (
        <HelpText className="mt-3">Loading league structure…</HelpText>
      ) : null}
    </div>
  )
}
