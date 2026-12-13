/*
 * FILE GUIDE — RelegationRulesEditor.jsx
 * What this is: Shared authoring UI for promotion/relegation rules on Create/Edit League.
 * What the user sees: Rule cards (zones, optional wildcard, playoff tournament create/attach).
 */
import { Link } from 'react-router-dom'

import {
  ActionButton,
  Field,
  FieldGrid,
  HelpPanel,
  HelpText,
  SelectInput,
  TextInput,
  ToggleField,
} from './AuthoringKit.jsx'
import { seriesLengthOptions } from '../lib/leagueAuthoring.js'
import { TiebreakerCriteriaEditor } from './TiebreakerCriteriaEditor.jsx'
import { createEmptyRelegationRule } from '../lib/relegationRulesDraft.js'

const RULE_TYPE_OPTIONS = [
  { value: 'bottom_n', label: 'Bottom N (relegate automatically)' },
  { value: 'top_n', label: 'Top N (promote automatically)' },
  { value: 'playoff', label: 'Playoff (tournament decides)' },
]

/**
 * Shared relegation rules editor.
 */
export function RelegationRulesEditor({
  rules,
  onChange,
  leagues = [],
  tournaments = [],
  structure = [],
  currentLeagueId = null,
  allowCreateTournament = true,
}) {
  const placementOptions = (structure || []).flatMap((subleague) =>
    (subleague.divisions || []).map((division) => ({
      subleague: subleague.name,
      division: division.name,
      label: `${subleague.name} / ${division.name}`,
    })),
  )

  function updateRule(index, patch) {
    onChange(rules.map((rule, ruleIndex) => (ruleIndex === index ? { ...rule, ...patch } : rule)))
  }

  function removeRule(index) {
    onChange(rules.filter((_, ruleIndex) => ruleIndex !== index))
  }

  function addRule() {
    onChange([...rules, createEmptyRelegationRule()])
  }

  return (
    <div className="space-y-4">
      <HelpPanel
        title="How promotion and relegation work"
        summary="Link this league to another tier. Target league must already exist."
      >
        <HelpText>
          Link this league to another tier with automatic top/bottom moves, or a playoff tournament the
          commissioner creates/attaches. Optional First season defers zones and moves until that year
          (blank = active now). Optional wildcard adds a standings zone after the primary spots. On Top N,
          you can also create a matching bottom-N relegation rule on the target league.
        </HelpText>
      </HelpPanel>

      {rules.length === 0 ? (
        <p className="border border-dashed border-rule-strong px-4 py-6 text-sm text-ink-muted">
          No promotion/relegation rules yet. Target league must already exist for cross-league links.
        </p>
      ) : null}

      {rules.map((rule, index) => {
        const fieldSize =
          (Number.parseInt(String(rule.spots || '1'), 10) || 1) +
          (rule.include_wildcard ? Number.parseInt(String(rule.wildcard_spots || '1'), 10) || 1 : 0)
        return (
          <div key={rule.id} className="border border-rule bg-paper-deep/40 p-4">
            <div className="mb-3 flex items-center justify-between gap-3">
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                Rule {index + 1}
              </p>
              <ActionButton type="button" tone="ghost" onClick={() => removeRule(index)}>
                Remove
              </ActionButton>
            </div>

            <FieldGrid>
              <Field
                label="Rule type"
                tip="Bottom N: those last clubs drop automatically. Top N: those first clubs promote automatically. Playoff: a tournament decides who moves. Example: Bottom N with spots 2 relegates the last two clubs."
              >
                <SelectInput
                  value={rule.rule_type}
                  onChange={(event) => updateRule(index, { rule_type: event.target.value })}
                >
                  {RULE_TYPE_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field
                label="Spots"
                tip="How many clubs move (or enter the playoff) from this zone. Example: 2 = bottom two drop."
              >
                <TextInput
                  type="number"
                  min="1"
                  value={rule.spots}
                  onChange={(event) => updateRule(index, { spots: event.target.value })}
                />
              </Field>
              <Field
                label="Target league"
                tip="The other tier this rule links to. Create that league first before saving a cross-league rule."
              >
                <SelectInput
                  value={rule.to_league_id}
                  onChange={(event) => {
                    const selected = leagues.find((league) => String(league.id) === event.target.value)
                    updateRule(index, {
                      to_league_id: event.target.value,
                      to_league_name: selected?.name || '',
                    })
                  }}
                >
                  <option value="">Select league…</option>
                  {leagues
                    .filter((league) => !currentLeagueId || String(league.id) !== String(currentLeagueId))
                    .map((league) => (
                      <option key={league.id} value={league.id}>
                        {league.name}
                      </option>
                    ))}
                </SelectInput>
              </Field>
              <Field
                label="Target division name"
                hint="Defaults to Main"
                tip="Division name inside the target league where clubs land. Leave as Main unless that league uses named divisions."
              >
                <TextInput
                  value={rule.to_division}
                  onChange={(event) =>
                    updateRule(index, { to_division: event.target.value, to_division_id: '' })
                  }
                />
              </Field>
              <Field
                label="First season"
                hint="Blank = active now"
                tip="Season year when zones and moves begin. Blank means the rule is active immediately. Example: 2004 means no zones or club moves until that season’s results are processed."
              >
                <TextInput
                  type="number"
                  min="1"
                  placeholder="e.g. 2004"
                  value={rule.start_season}
                  onChange={(event) => updateRule(index, { start_season: event.target.value })}
                />
              </Field>
            </FieldGrid>

            <div className="mt-4 space-y-3">
              <ToggleField
                label="Whole-league scope"
                hint="On ranks the full table; off uses one division."
                tip="On: every club in this league counts toward the zone. Off: only clubs in the chosen division count."
                checked={Boolean(rule.league_scope)}
                onChange={(value) => updateRule(index, { league_scope: value })}
              />
              {!rule.league_scope ? (
                <Field
                  label="From division"
                  tip="Which division’s standings feed this rule when whole-league scope is off."
                >
                  <SelectInput
                    value={
                      rule.from_subleague && rule.from_division
                        ? `${rule.from_subleague}|${rule.from_division}`
                        : ''
                    }
                    onChange={(event) => {
                      const [from_subleague, from_division] = event.target.value.split('|')
                      updateRule(index, { from_subleague, from_division })
                    }}
                  >
                    <option value="">Select division…</option>
                    {placementOptions.map((option) => (
                      <option key={option.label} value={`${option.subleague}|${option.division}`}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
              ) : null}

              <ToggleField
                label="Include wildcard"
                hint="Optional second band after the main spots."
                tip="Adds another standings zone after the primary spots (for example two automatic moves plus one wildcard). Off by default."
                checked={Boolean(rule.include_wildcard)}
                onChange={(value) => updateRule(index, { include_wildcard: value })}
              />
              {rule.include_wildcard ? (
                <Field
                  label="Wildcard spots"
                  tip="How many clubs sit in the wildcard band after the primary spots."
                >
                  <TextInput
                    type="number"
                    min="1"
                    value={rule.wildcard_spots}
                    onChange={(event) => updateRule(index, { wildcard_spots: event.target.value })}
                  />
                </Field>
              ) : null}

              {rule.rule_type === 'top_n' ? (
                <ToggleField
                  label="Also create reciprocal relegation"
                  hint="Off by default — adds matching bottom N on the target league."
                  tip="Creates a bottom-N relegation rule on the target league pointing back here, with the same spots and first season. Prevents one-sided promotion ladders. Existing matching bottom-N rules are reused instead of duplicated."
                  checked={Boolean(rule.create_reciprocal)}
                  onChange={(value) => updateRule(index, { create_reciprocal: value })}
                />
              ) : null}

              <div className="border border-rule bg-paper-deep/40 p-3">
                <p className="mb-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                  Standings tiebreakers
                </p>
                <p className="mb-3 text-xs text-ink-faint">
                  Used when Top N / Bottom N teams are tied on wins and losses. Default is Mini Table → H2H → Games.
                </p>
                <TiebreakerCriteriaEditor
                  value={rule.tiebreakers}
                  onChange={(next) => updateRule(index, { tiebreakers: next })}
                />
              </div>

              {rule.rule_type === 'playoff' ? (
                <div className="space-y-3 border border-link/30 bg-navy-soft p-3">
                  <p className="text-sm text-ink">
                    Playoff field size: {fieldSize} (must be 2, 4, or 8 when creating a tournament).
                  </p>
                  {allowCreateTournament ? (
                    <ToggleField
                      label="Create tournament for this playoff"
                      hint="Builds a recurring club playoff from these spots."
                      tip="Creates a yearly Postseason I club tournament seeded from this rule’s standings spots. Turn off to attach an existing tournament instead."
                      checked={Boolean(rule.create_tournament)}
                      onChange={(value) =>
                        updateRule(index, {
                          create_tournament: value,
                          tournament_id: value ? '' : rule.tournament_id,
                        })
                      }
                    />
                  ) : null}
                  {rule.create_tournament ? (
                    <>
                      <Field
                        label="Tournament name (optional)"
                        tip="Display name for the new playoff. Blank uses a generated name from the league."
                      >
                        <TextInput
                          value={rule.tournament_name}
                          onChange={(event) => updateRule(index, { tournament_name: event.target.value })}
                          placeholder="e.g. ESL Relegation Playoff"
                        />
                      </Field>
                      <Field
                        label="Series length"
                        tip="Series length for each playoff series. Example: Best of 5 (first to 3 wins)."
                      >
                        <SelectInput
                          value={rule.series_length}
                          onChange={(event) => updateRule(index, { series_length: event.target.value })}
                        >
                          {seriesLengthOptions.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                    </>
                  ) : (
                    <Field
                      label="Attach existing tournament"
                      tip="Pick a tournament that already exists. If you need a new one, create it first, then come back."
                      hint={
                        <>
                          Or{' '}
                          <Link to="/create-tournament" className="text-link hover:text-link-hover">
                            create a tournament
                          </Link>{' '}
                          first, then attach it here.
                        </>
                      }
                    >
                      <SelectInput
                        value={rule.tournament_id}
                        onChange={(event) => updateRule(index, { tournament_id: event.target.value })}
                      >
                        <option value="">None (warns at season end until attached)</option>
                        {tournaments.map((tournament) => (
                          <option key={tournament.id} value={tournament.id}>
                            {tournament.name} (#{tournament.id})
                          </option>
                        ))}
                      </SelectInput>
                    </Field>
                  )}
                </div>
              ) : null}
            </div>
          </div>
        )
      })}

      <ActionButton type="button" onClick={addRule}>
        Add rule
      </ActionButton>
    </div>
  )
}

export default RelegationRulesEditor
