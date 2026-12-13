/*
 * FILE GUIDE — RulePackFields.jsx
 * What this is: Adjustable on-field rules plus built-in and saved presets (SIM-293 / SIM-301).
 * What the user sees: Sliders and step rows for innings, DH, ghost, mercy, ties, roster
 *   limits, counts, pitching rules, drop-third-strike, and defense shapes.
 * API endpoints: GET/POST/DELETE /api/world/rule-pack/presets. Parents still save the pack.
 */
import { useEffect, useState } from 'react'

import { Panel } from './AppSection.jsx'
import { ActionButton, Field, SelectInput, TextInput, ToggleField } from './AuthoringKit.jsx'
import { deleteJson, getJson, postJson } from '../lib/api.js'
import { RULE_PACK_PRESETS, describeRulePack, rulePackFormFields, rulePackToApi } from '../lib/rulePack.js'

const BASES = [
  { value: 1, label: '1st' },
  { value: 2, label: '2nd' },
  { value: 3, label: '3rd' },
]

/**
 * Slider plus a number box for a bounded integer.
 */
function SliderNumber({ min, max, value, onChange, disabled }) {
  const number = Number(value)
  const safe = Number.isFinite(number) ? number : min
  return (
    <div className="flex items-center gap-3">
      <input
        type="range"
        min={min}
        max={max}
        value={safe}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="h-2 w-full accent-link"
      />
      <TextInput
        type="number"
        min={min}
        max={max}
        value={value ?? ''}
        disabled={disabled}
        className="w-20"
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

/**
 * Editable rule pack. `onApply` replaces the whole pack (presets). `onUpdate` edits one field.
 */
export function RulePackFields({ values, onUpdate, onApply = null, disabled = false }) {
  const pack = values || rulePackFormFields(null)
  const [presets, setPresets] = useState(RULE_PACK_PRESETS)
  const [presetName, setPresetName] = useState('')
  const [presetError, setPresetError] = useState('')
  const [savingPreset, setSavingPreset] = useState(false)

  useEffect(() => {
    let cancelled = false
    getJson('/api/world/rule-pack')
      .then((body) => {
        if (!cancelled && Array.isArray(body?.presets) && body.presets.length) {
          setPresets(body.presets)
        }
      })
      .catch(() => {
        /* Built-in buttons still work if the catalog request fails. */
      })
    return () => {
      cancelled = true
    }
  }, [])

  function emit(partial) {
    if (onApply && Object.keys(partial).length > 1) {
      onApply({ ...rulePackFormFields(pack), ...partial })
      return
    }
    for (const [key, value] of Object.entries(partial)) {
      onUpdate(key, value)
    }
  }

  function applyPreset(presetPack) {
    const form = rulePackFormFields(presetPack)
    if (onApply) {
      onApply(form)
      return
    }
    for (const [key, value] of Object.entries(form)) {
      onUpdate(key, value)
    }
  }

  function setGhostSteps(steps) {
    const first = steps[0]
    emit({
      ghost_steps: steps,
      ghost_runner_from_inning: first ? String(first.from_inning) : pack.ghost_runner_from_inning,
    })
  }

  function setMercySteps(steps) {
    const first = steps[0]
    emit({
      mercy_steps: steps,
      mercy_rule_after_inning: first ? String(first.after_inning) : pack.mercy_rule_after_inning,
      mercy_rule_run_diff: first ? String(first.run_diff) : pack.mercy_rule_run_diff,
    })
  }

  async function savePreset() {
    setPresetError('')
    setSavingPreset(true)
    try {
      const saved = await postJson('/api/world/rule-pack/presets', {
        label: presetName.trim(),
        pack: rulePackToApi(pack),
      })
      setPresets(saved.presets || presets)
      setPresetName('')
    } catch (error) {
      setPresetError(error?.message || 'Could not save this preset.')
    } finally {
      setSavingPreset(false)
    }
  }

  async function removePreset(presetId) {
    setPresetError('')
    try {
      const saved = await deleteJson(`/api/world/rule-pack/presets/${presetId}`)
      setPresets(saved.presets || presets.filter((preset) => preset.id !== presetId))
    } catch (error) {
      setPresetError(error?.message || 'Could not delete that preset.')
    }
  }

  const ghostSteps = Array.isArray(pack.ghost_steps) ? pack.ghost_steps : []
  const mercySteps = Array.isArray(pack.mercy_steps) ? pack.mercy_steps : []
  const [parks, setParks] = useState([])

  useEffect(() => {
    let cancelled = false
    getJson('/api/parks?limit=200')
      .then((body) => {
        if (!cancelled && Array.isArray(body)) setParks(body)
        else if (!cancelled && Array.isArray(body?.parks)) setParks(body.parks)
      })
      .catch(() => {
        /* Ballpark picker stays a free-text id if the list fails. */
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="space-y-4">
      <div>
        <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Presets</p>
        <p className="mt-1 text-sm text-ink-muted">
          A preset fills every control. Change any value after, then save your own preset to reuse it.
        </p>
        <div className="mt-2 flex flex-wrap gap-2">
          {presets.map((preset) => (
            <span key={preset.id} className="inline-flex items-center gap-1">
              <ActionButton type="button" disabled={disabled} onClick={() => applyPreset(preset.pack)}>
                {preset.label}
              </ActionButton>
              {preset.custom ? (
                <ActionButton type="button" disabled={disabled} onClick={() => removePreset(preset.id)}>
                  Remove
                </ActionButton>
              ) : null}
            </span>
          ))}
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <Field label="Save this pack" hint="Name it and it joins the preset list." className="min-w-[16rem] flex-1">
            <TextInput
              value={presetName}
              disabled={disabled || savingPreset}
              placeholder="My 12-inning mercy"
              onChange={(event) => setPresetName(event.target.value)}
            />
          </Field>
          <ActionButton type="button" tone="accent" disabled={disabled || savingPreset || !presetName.trim()} onClick={savePreset}>
            {savingPreset ? 'Saving...' : 'Save preset'}
          </ActionButton>
        </div>
        {presetError ? <p className="mt-2 text-sm text-danger">{presetError}</p> : null}
      </div>

      <Field label="Regulation innings" hint="3 to 21. 7 is a short game. 9 is the pro standard.">
        <SliderNumber
          min={3}
          max={21}
          value={pack.regulation_innings ?? '9'}
          disabled={disabled}
          onChange={(value) => onUpdate('regulation_innings', value)}
        />
      </Field>
      <ToggleField
        label="Use designated hitter"
        hint="Off means the pitcher hits in a nine-man lineup."
        tip="On: a designated hitter bats instead of the pitcher. Off: the pitcher hits in a nine-man lineup. Example: Off is National League-style pitcher hitting."
        checked={pack.uses_dh !== false}
        onChange={(value) => onUpdate('uses_dh', value)}
        disabled={disabled}
      />
      <ToggleField
        label="Pitchers hit"
        hint="With the DH also on, the pitcher bats too and the lineup is 10."
        tip="On with the DH also on: the pitcher bats and the lineup is 10. Off: the DH bats in the pitcher's slot. Default is off."
        checked={Boolean(pack.pitchers_hit)}
        onChange={(value) => onUpdate('pitchers_hit', value)}
        disabled={disabled}
      />

      <ToggleField
        label="Extra-inning ghost runners"
        hint="Each row starts at that inning and replaces the row before it. Bases can stack."
        tip="Off: extra innings start with empty bases. On: from the chosen inning, the listed bases start occupied. A later row replaces the earlier one. Example: from inning 10, a runner on 2nd; from inning 12, runners on 1st and 2nd."
        checked={Boolean(pack.extra_inning_ghost_runner)}
        onChange={(value) => {
          emit({
            extra_inning_ghost_runner: value,
            ghost_steps: value && ghostSteps.length === 0
              ? [{ from_inning: pack.ghost_runner_from_inning || '10', bases: [2] }]
              : ghostSteps,
          })
        }}
        disabled={disabled}
      />
      {pack.extra_inning_ghost_runner ? (
        <div className="space-y-3">
          {ghostSteps.map((step, index) => (
            <div key={`ghost-${index}`} className="grid gap-3 border border-rule p-3 sm:grid-cols-[8rem_1fr_auto]">
              <Field label="From inning">
                <TextInput
                  type="number"
                  min="1"
                  max="30"
                  value={step.from_inning}
                  disabled={disabled}
                  onChange={(event) => {
                    const next = ghostSteps.map((row, rowIndex) =>
                      rowIndex === index ? { ...row, from_inning: event.target.value } : row,
                    )
                    setGhostSteps(next)
                  }}
                />
              </Field>
              <Field label="Runners on">
                <div className="flex flex-wrap gap-3 pt-1">
                  {BASES.map((base) => {
                    const checked = (step.bases || []).includes(base.value)
                    return (
                      <span key={base.value} className="inline-flex items-center gap-2 text-sm text-ink">
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={disabled}
                          onChange={() => {
                            const bases = new Set(step.bases || [])
                            if (checked) bases.delete(base.value)
                            else bases.add(base.value)
                            const next = ghostSteps.map((row, rowIndex) =>
                              rowIndex === index ? { ...row, bases: [...bases].sort() } : row,
                            )
                            setGhostSteps(next)
                          }}
                        />
                        {base.label}
                      </span>
                    )
                  })}
                </div>
              </Field>
              <div className="flex items-end">
                <ActionButton
                  type="button"
                  disabled={disabled || ghostSteps.length < 2}
                  onClick={() => setGhostSteps(ghostSteps.filter((_, rowIndex) => rowIndex !== index))}
                >
                  Remove
                </ActionButton>
              </div>
            </div>
          ))}
          <ActionButton
            type="button"
            disabled={disabled}
            onClick={() => {
              const last = Number(ghostSteps[ghostSteps.length - 1]?.from_inning || 9)
              setGhostSteps([...ghostSteps, { from_inning: String(Math.min(30, last + 1)), bases: [2] }])
            }}
          >
            Add ghost step
          </ActionButton>
        </div>
      ) : null}

      <ToggleField
        label="Mercy rule"
        hint="A chain of leads. Example: 20 after 3, 15 after 4, 10 after 6, 8 after 7."
        tip="Off: a game continues regardless of the lead. On: each step ends the game once that inning is complete and the lead is at least the run differential. Later steps replace earlier ones. Mercy walk-off can end the game after the top half if the home team already leads by that margin."
        checked={Boolean(pack.mercy_rule_enabled)}
        onChange={(value) => {
          emit({
            mercy_rule_enabled: value,
            mercy_steps: value && mercySteps.length === 0
              ? [{ after_inning: pack.mercy_rule_after_inning || '7', run_diff: pack.mercy_rule_run_diff || '10' }]
              : mercySteps,
          })
        }}
        disabled={disabled}
      />
      {pack.mercy_rule_enabled ? (
        <div className="space-y-3">
          {mercySteps.map((step, index) => (
            <div key={`mercy-${index}`} className="grid gap-3 border border-rule p-3 sm:grid-cols-3">
              <Field label="After inning" hint="1–21">
                <SliderNumber
                  min={1}
                  max={21}
                  value={step.after_inning}
                  disabled={disabled}
                  onChange={(value) => {
                    const next = mercySteps.map((row, rowIndex) =>
                      rowIndex === index ? { ...row, after_inning: value } : row,
                    )
                    setMercySteps(next)
                  }}
                />
              </Field>
              <Field label="Run differential" hint="1–50">
                <SliderNumber
                  min={1}
                  max={50}
                  value={step.run_diff}
                  disabled={disabled}
                  onChange={(value) => {
                    const next = mercySteps.map((row, rowIndex) =>
                      rowIndex === index ? { ...row, run_diff: value } : row,
                    )
                    setMercySteps(next)
                  }}
                />
              </Field>
              <div className="flex items-end">
                <ActionButton
                  type="button"
                  disabled={disabled || mercySteps.length < 2}
                  onClick={() => setMercySteps(mercySteps.filter((_, rowIndex) => rowIndex !== index))}
                >
                  Remove
                </ActionButton>
              </div>
            </div>
          ))}
          <ActionButton
            type="button"
            disabled={disabled}
            onClick={() => {
              const last = Number(mercySteps[mercySteps.length - 1]?.after_inning || 3)
              setMercySteps([...mercySteps, { after_inning: String(Math.min(21, last + 1)), run_diff: '10' }])
            }}
          >
            Add mercy step
          </ActionButton>
          <ToggleField
            label="Mercy walk-off"
            hint="If the home team is already up by that margin after the top half, skip the bottom and end the game."
            checked={pack.mercy_walkoff !== false}
            onChange={(value) => onUpdate('mercy_walkoff', value)}
            disabled={disabled}
          />
        </div>
      ) : null}

      <Field
        label="Still tied after inning"
        hint="0 keeps playing until someone leads. Otherwise the game stops here."
        tip="0 means extra innings continue until one team leads. A number such as 12 stops the game if the score is still level after that inning. What happens next is Take a tie or Replay."
      >
        <SliderNumber
          min={0}
          max={30}
          value={pack.tie_after_inning ?? '0'}
          disabled={disabled}
          onChange={(value) => onUpdate('tie_after_inning', value)}
        />
      </Field>
      {Number(pack.tie_after_inning) > 0 ? (
        <Field
          label="If it is still tied"
          hint="Replay plays the game once more. Take a tie leaves the score level."
          tip="Take a tie records the level score. Replay plays the game once more. Example: still tied after 12 with Take a tie leaves both clubs with the same runs."
        >
          <SelectInput
            value={pack.tied_game_result === 'replay' ? 'replay' : 'tie'}
            disabled={disabled}
            onChange={(event) => onUpdate('tied_game_result', event.target.value)}
          >
            <option value="tie">Take a tie</option>
            <option value="replay">Replay</option>
          </SelectInput>
        </Field>
      ) : null}

      <p className="pt-2 text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Roster limits</p>
      <p className="text-sm text-ink-muted">0 means no rule. Caps reject moves; minimums are checked on submit. Players are never deleted to meet a minimum.</p>
      <Field
        label="Limit mode"
        hint="Total caps the whole active roster. Split caps pitchers and hitters separately."
        tip="Total active roster uses one min and max for everyone on the active list. Split pitchers / hitters uses separate pitcher and hitter caps. Example: split with 13 pitchers and 13 hitters is different from a total cap of 26."
      >
        <SelectInput
          value={pack.roster_limit_mode === 'split' ? 'split' : 'total'}
          disabled={disabled}
          onChange={(event) => onUpdate('roster_limit_mode', event.target.value)}
        >
          <option value="total">Total active roster</option>
          <option value="split">Split pitchers / hitters</option>
        </SelectInput>
      </Field>
      {pack.roster_limit_mode === 'split' ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Active pitchers min">
            <SliderNumber min={0} max={40} value={pack.active_pitchers_min ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_pitchers_min', value)} />
          </Field>
          <Field label="Active pitchers max" hint="0 = no cap">
            <SliderNumber min={0} max={40} value={pack.active_pitchers_max ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_pitchers_max', value)} />
          </Field>
          <Field label="Active hitters min">
            <SliderNumber min={0} max={40} value={pack.active_hitters_min ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_hitters_min', value)} />
          </Field>
          <Field label="Active hitters max" hint="0 = no cap">
            <SliderNumber min={0} max={40} value={pack.active_hitters_max ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_hitters_max', value)} />
          </Field>
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Active roster min">
            <SliderNumber min={0} max={50} value={pack.active_roster_min ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_roster_min', value)} />
          </Field>
          <Field label="Active roster max" hint="0 = no cap">
            <SliderNumber min={0} max={50} value={pack.active_roster_max ?? '0'} disabled={disabled} onChange={(value) => onUpdate('active_roster_max', value)} />
          </Field>
        </div>
      )}
      <Field label="Reserve roster max" hint="0 = no cap. Overflow from an active cap can sit on reserve.">
        <SliderNumber min={0} max={80} value={pack.reserve_roster_max ?? '0'} disabled={disabled} onChange={(value) => onUpdate('reserve_roster_max', value)} />
      </Field>

      <p className="pt-2 text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Ballpark</p>
      <ToggleField
        label="Constant ballpark in league"
        hint="On: every league game uses the chosen park. Club park bindings stay but are unused for league games."
        checked={Boolean(pack.constant_ballpark)}
        onChange={(value) => onUpdate('constant_ballpark', value)}
        disabled={disabled}
      />
      {pack.constant_ballpark ? (
        <Field label="League ballpark" hint="Required when the constant-park flag is on.">
          {parks.length ? (
            <SelectInput
              value={pack.league_ballpark_id || ''}
              disabled={disabled}
              onChange={(event) => onUpdate('league_ballpark_id', event.target.value)}
            >
              <option value="">Select a park…</option>
              {parks.map((park) => (
                <option key={park.id} value={String(park.id)}>
                  {park.name || `Park #${park.id}`}
                  {park.city ? ` — ${park.city}` : ''}
                </option>
              ))}
            </SelectInput>
          ) : (
            <TextInput
              type="number"
              min="1"
              value={pack.league_ballpark_id || ''}
              disabled={disabled}
              placeholder="Ballpark id"
              onChange={(event) => onUpdate('league_ballpark_id', event.target.value)}
            />
          )}
        </Field>
      ) : null}

      <p className="pt-2 text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Count settings</p>
      <Field label="Balls for a walk" hint="Default 4. Still one roll per PA; walk chance scales from the 4-ball baseline.">
        <SliderNumber min={1} max={6} value={pack.balls_for_walk ?? '4'} disabled={disabled} onChange={(value) => onUpdate('balls_for_walk', value)} />
      </Field>
      <Field label="Strikes for a strikeout" hint="Default 3. Strikeout chance scales from the 3-strike baseline. Outs stay 3.">
        <SliderNumber min={1} max={5} value={pack.strikes_for_strikeout ?? '3'} disabled={disabled} onChange={(value) => onUpdate('strikes_for_strikeout', value)} />
      </Field>

      <p className="pt-2 text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Pitching changes</p>
      <Field label="Max pitches per game" hint="0 = no cap. At the cap, force a change before the next batter if a legal reliever exists.">
        <SliderNumber min={0} max={150} value={pack.max_pitches_per_game ?? '0'} disabled={disabled} onChange={(value) => onUpdate('max_pitches_per_game', value)} />
      </Field>
      <Field label="Min batters faced" hint="0 = off. Blocks voluntary pitching changes until the pitcher has faced this many.">
        <SliderNumber min={0} max={27} value={pack.min_batters_faced ?? '0'} disabled={disabled} onChange={(value) => onUpdate('min_batters_faced', value)} />
      </Field>
      <Field
        label="Pitcher reentry"
        tip="Banned: a pitcher who leaves the game cannot return. Allowed: a pitcher who left can come back later in the same game. Default is banned."
      >
        <SelectInput
          value={pack.pitcher_reentry === 'allowed' ? 'allowed' : 'banned'}
          disabled={disabled}
          onChange={(event) => onUpdate('pitcher_reentry', event.target.value)}
        >
          <option value="banned">Banned (default)</option>
          <option value="allowed">Allowed</option>
        </SelectInput>
      </Field>
      <ToggleField
        label="Lose DH when the starter leaves"
        hint="Only applies when the DH is on. The pitcher then hits in the vacated DH slot."
        checked={Boolean(pack.lose_dh_when_starter_leaves)}
        onChange={(value) => onUpdate('lose_dh_when_starter_leaves', value)}
        disabled={disabled || pack.uses_dh === false}
      />

      <p className="pt-2 text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Strikeouts & defense</p>
      <ToggleField
        label="Drop third strike"
        hint="Off: every strikeout is an out. On: the batter can reach when first is open or there are two outs."
        checked={Boolean(pack.drop_third_strike)}
        onChange={(value) => onUpdate('drop_third_strike', value)}
        disabled={disabled}
      />
      <Field
        label="Defense shape"
        hint="Commissioner picks one. Lineups must match the shape."
        tip="Standard: 3 outfielders and 4 infielders. Four outfielders: 4 outfielders and 3 infielders. Five infielders: 2 outfielders and 5 infielders. The lineup must match the chosen shape."
      >
        <SelectInput
          value={pack.defense_shape || 'standard'}
          disabled={disabled}
          onChange={(event) => onUpdate('defense_shape', event.target.value)}
        >
          <option value="standard">Standard — 3 OF / 4 IF</option>
          <option value="four_outfield">Four outfielders — 4 OF / 3 IF</option>
          <option value="five_infield">Five infielders — 2 OF / 5 IF</option>
        </SelectInput>
      </Field>
    </div>
  )
}

/**
 * Tournament editor: off inherits league then world. On stores this event's pack.
 */
export function TournamentRulePackSection({
  info,
  onUpdate,
  inheritedPack = null,
  disabled = false,
}) {
  const override = Boolean(info.rule_pack_override)
  const current = info.rule_pack || rulePackFormFields(null)

  return (
    <Panel
      title="On-field rules"
      subtitle="This event can use its own pack. Otherwise games use the league pack, then world defaults."
      followExpandAll={false}
      defaultExpanded={false}
    >
      <ToggleField
        label="Custom rules for this event"
        hint="Off leaves the pack empty so tournament games inherit. On saves a pack that overrides the league."
        checked={override}
        disabled={disabled}
        onChange={(value) => {
          onUpdate('rule_pack_override', value)
          if (value) {
            onUpdate('rule_pack', rulePackFormFields(info.rule_pack || inheritedPack))
          }
        }}
      />
      {override ? (
        <div className="mt-4">
          <RulePackFields
            values={current}
            disabled={disabled}
            onUpdate={(field, value) => onUpdate('rule_pack', { ...current, [field]: value })}
            onApply={(form) => onUpdate('rule_pack', form)}
          />
        </div>
      ) : (
        <p className="mt-3 text-sm text-ink-muted">Inheriting {describeRulePack(inheritedPack)}.</p>
      )}
    </Panel>
  )
}
