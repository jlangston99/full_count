/*
 * FILE GUIDE — BqSpreadSetting.jsx
 * What this is: Commissioner controls for stored baseball-quality growth and the milestone ladder.
 * What the user sees: Freeze BQ, growth knobs, and commissioner-authored milestones only.
 * API endpoints: GET /api/world/status, PATCH /api/world/settings
 */
import { useEffect, useState } from 'react'

import { HelpTip } from './AuthoringKit.jsx'
import { patchJson, useJson } from '../lib/api.js'
import {
  commissionerLadderRows,
  freezeBqGrowthPatch,
  isBqGrowthFrozen,
  unfreezeBqGrowthPatch,
} from '../lib/bqGrowthUi.js'

const SOURCE_OPTIONS = [
  { value: 'land', label: 'Land borders only' },
  { value: 'land_and_league', label: 'Land borders and same club league' },
]

const TRIGGER_OPTIONS = [
  {
    value: 'new_rung_gap2',
    label: 'New rung this year, neighbor at least 2 tiers higher',
  },
  { value: 'any_higher', label: 'Eligible above current, any stronger neighbor' },
]

const RUNG_OPTIONS = [0, 1, 2, 3, 4, 5, 6]

const fieldClass =
  'border border-rule bg-paper-raised px-2 py-1.5 text-sm font-medium normal-case tracking-normal text-ink outline-none focus:border-ink'

/**
 * SIM-411 / SIM-488 BQ growth knobs + freeze + custom ladder. The premade
 * built-in pack is gone; only commissioner-authored milestones apply.
 * Offseason confirm still gates the write.
 */
export default function BqSpreadSetting() {
  const world = useJson('/api/world/status')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const growth = world.data?.active?.bq_growth
  const allLadder = world.data?.active?.bq_ladder || []
  const customs = commissionerLadderRows(allLadder)
  const kinds = world.data?.active?.bq_ladder_kinds || []
  const [draft, setDraft] = useState(null)
  const [adding, setAdding] = useState(false)
  const [newKind, setNewKind] = useState('clubs')
  const [knobValues, setKnobValues] = useState({})
  const [newRung, setNewRung] = useState('1')
  const [compoundKeys, setCompoundKeys] = useState([])
  const [compoundOperator, setCompoundOperator] = useState('any')
  const [compoundRequired, setCompoundRequired] = useState('2')
  const frozen = isBqGrowthFrozen(growth)
  const addKind = kinds.find((kind) => kind.id === newKind)
  const placeKnobValue = Number(knobValues.place)
  const showDeepPlaceHint =
    adding &&
    (newKind === 'top_at_prestige' ||
      newKind === 'field_place' ||
      addKind?.params?.result === 'place') &&
    Number.isFinite(placeKnobValue) &&
    placeKnobValue > 4

  useEffect(() => {
    if (growth) {
      setDraft({
        max_climb: String(growth.max_climb),
        neighbor_leak: String(growth.neighbor_leak),
      })
    }
  }, [growth])

  if (!world.data?.has_active || !growth) {
    return null
  }

  async function save(body, failure) {
    setBusy(true)
    setError(null)
    try {
      await patchJson('/api/world/settings', body)
      world.reload()
      return true
    } catch (err) {
      setError(err?.message || failure)
      return false
    } finally {
      setBusy(false)
    }
  }

  function valuesFor(kind) {
    const next = {}
    for (const knob of kind?.knobs || []) {
      next[knob.key] = knob.default == null ? '' : String(knob.default)
    }
    return next
  }

  function openAdd() {
    const first = kinds[0]
    setNewKind(first?.id || 'clubs')
    setKnobValues(valuesFor(first))
    setCompoundKeys([])
    setCompoundOperator('any')
    setCompoundRequired('2')
    setNewRung('1')
    setAdding(true)
    setError(null)
  }

  function changeKind(kindId) {
    const kind = kinds.find((item) => item.id === kindId)
    setNewKind(kindId)
    setKnobValues(valuesFor(kind))
    if (kindId === 'compound') {
      setCompoundKeys([])
      setCompoundOperator('any')
      setCompoundRequired('2')
    }
  }

  async function submitAdd() {
    const kind = kinds.find((item) => item.id === newKind)
    if (newKind === 'compound') {
      const conditionKeys = compoundKeys
      const conditionRows = customs.filter(
        (row) => row.kind !== 'compound' && conditionKeys.includes(row.key),
      )
      const conditions = conditionRows.map((row) => ({
        kind: row.kind,
        params: row.params || {},
      }))
      if (conditions.length < 2) {
        setError('Choose at least 2 custom conditions for a compound milestone.')
        return
      }
      const payload = {
        kind: 'compound',
        rung: Number(newRung),
        operator: compoundOperator,
        required: compoundOperator === 'n_of' ? Number(compoundRequired) : 1,
        conditions,
      }
      const saved = await save({ bq_ladder: { add: payload } }, 'Could not add that compound milestone.')
      if (saved) setAdding(false)
      return
    }
    const payload = { kind: newKind, rung: Number(newRung) }
    for (const knob of kind?.knobs || []) {
      const raw = knobValues[knob.key]
      if (knob.type === 'number') {
        if (knob.optional && (raw === '' || raw == null)) continue
        payload[knob.key] = Number(raw)
      } else if (raw !== '' && raw != null) {
        payload[knob.key] = raw
      }
    }
    const saved = await save({ bq_ladder: { add: payload } }, 'Could not add that milestone.')
    if (saved) setAdding(false)
  }

  function saveNumber(key) {
    const raw = draft?.[key]
    const value = Number(raw)
    if (!Number.isFinite(value)) {
      setError('Enter a number from 0 to 6.')
      return
    }
    save({ bq_growth: { [key]: value } }, 'Could not save baseball quality growth.')
  }

  function toggleFreeze(checked) {
    const patch = checked ? freezeBqGrowthPatch() : unfreezeBqGrowthPatch()
    setDraft({
      max_climb: String(patch.max_climb),
      neighbor_leak: String(patch.neighbor_leak),
    })
    save({ bq_growth: patch }, 'Could not freeze or unfreeze baseball quality.')
  }

  function renderMilestoneRow(field, { removable = false } = {}) {
    return (
      <li key={field.key} className="flex items-center gap-3 text-sm text-ink">
        <input
          type="checkbox"
          aria-label={`Turn ${field.label} on or off`}
          checked={field.enabled !== false}
          disabled={busy}
          onChange={(event) =>
            save(
              { bq_ladder: { [field.key]: { enabled: event.target.checked } } },
              'Could not turn that milestone on or off.',
            )
          }
        />
        <span className={field.enabled === false ? 'text-ink-muted' : ''}>{field.label}</span>
        <select
          aria-label={`${field.label} rung`}
          className={`ml-auto w-24 ${fieldClass}`}
          disabled={busy}
          value={String(field.rung)}
          onChange={(event) =>
            save(
              { bq_ladder: { [field.key]: Number(event.target.value) } },
              'Could not save that milestone rung.',
            )
          }
        >
          {RUNG_OPTIONS.map((rung) => (
            <option key={rung} value={rung}>
              {rung}
            </option>
          ))}
        </select>
        {removable ? (
          <button
            type="button"
            className="border border-rule px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-muted hover:border-rule-strong hover:text-ink"
            disabled={busy}
            aria-label={`Remove ${field.label}`}
            onClick={() => save({ bq_ladder: { remove: field.key } }, 'Could not remove that milestone.')}
          >
            Remove
          </button>
        ) : null}
      </li>
    )
  }

  return (
    <div className="mt-3 max-w-3xl space-y-4">
      <p className="text-xs text-ink-muted">
        On-field rule pack does not control BQ. Set Max climb to 0 (or Freeze) to stop all climbs.
        Only the custom milestones you add below can raise quality.
      </p>

      <label className="flex items-start gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
        <input
          type="checkbox"
          className="mt-0.5"
          aria-label="Freeze baseball quality"
          checked={frozen}
          disabled={busy}
          onChange={(event) => toggleFreeze(event.target.checked)}
        />
        <span>
          <span className="inline-flex items-center gap-1">
            Freeze baseball quality
            <HelpTip
              content="On stops stored nation baseball quality from rising. Max climb 0.25 means a nation can rise at most a quarter-rung this offseason; Freeze sets that climb and neighbor leak to 0. Off restores the slow historic climb."
              label="About freezing baseball quality"
            />
          </span>
          <span className="mt-1 block text-xs font-normal normal-case tracking-normal text-ink-muted">
            Sets Max climb and Neighbor leak to 0 so stored nation BQ cannot rise from milestones or
            contagion. Uncheck to restore a slow historic climb (1.0 / 0.25).
          </span>
        </span>
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          <span className="inline-flex items-center gap-1">
            Max climb / offseason
            <HelpTip
              content="Largest baseball-quality rise a nation can take in one offseason. Example: 0.25 means at most a quarter-rung. 0 stops climbs. Freeze also forces this to 0."
              label="About max climb"
            />
          </span>
          <input
            aria-label="Max climb per offseason"
            type="number"
            min="0"
            max="6"
            step="0.05"
            className={fieldClass}
            disabled={busy}
            value={draft?.max_climb ?? ''}
            onChange={(event) => setDraft((current) => ({ ...(current || {}), max_climb: event.target.value }))}
            onBlur={() => saveNumber('max_climb')}
          />
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          <span className="inline-flex items-center gap-1">
            Neighbor leak
            <HelpTip
              content="How much a stronger neighbor can pull a nation's baseball quality upward. Example: 0.25 lets a qualifying neighbor add at most a quarter-rung. 0 turns contagion off."
              label="About neighbor leak"
            />
          </span>
          <input
            aria-label="Neighbor leak"
            type="number"
            min="0"
            max="6"
            step="0.05"
            className={fieldClass}
            disabled={busy}
            value={draft?.neighbor_leak ?? ''}
            onChange={(event) => setDraft((current) => ({ ...(current || {}), neighbor_leak: event.target.value }))}
            onBlur={() => saveNumber('neighbor_leak')}
          />
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          <span className="inline-flex items-center gap-1">
            Neighbor sources
            <HelpTip
              content="Land borders only counts nations that share a border. Land borders and same club league also counts nations whose clubs share a league, even without a border."
              label="About neighbor sources"
            />
          </span>
          <select
            aria-label="Neighbor sources"
            className={fieldClass}
            disabled={busy}
            value={growth.neighbor_sources}
            onChange={(event) =>
              save({ bq_growth: { neighbor_sources: event.target.value } }, 'Could not save neighbor sources.')
            }
          >
            {SOURCE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          <span className="inline-flex items-center gap-1">
            Leak trigger
            <HelpTip
              content="New rung this year, neighbor at least 2 tiers higher: leak starts only after a nation earns a new rung and a neighbor is two or more tiers above it. Eligible above current, any stronger neighbor: any neighbor already above the current rung can leak."
              label="About leak trigger"
            />
          </span>
          <select
            aria-label="Leak trigger"
            className={fieldClass}
            disabled={busy}
            value={growth.leak_trigger}
            onChange={(event) =>
              save({ bq_growth: { leak_trigger: event.target.value } }, 'Could not save the leak trigger.')
            }
          >
            {TRIGGER_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <label className="flex items-start gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={Boolean(growth.leak_once)}
          disabled={busy}
          onChange={(event) =>
            save({ bq_growth: { leak_once: event.target.checked } }, 'Could not save leak once per rung.')
          }
        />
        <span>
          <span className="inline-flex items-center gap-1">
            Leak once per rung
            <HelpTip
              content="On: a nation can take neighbor leak only once while it sits on a given rung. Off: leak can apply again on later offseasons. Confirm still gates the write."
              label="About leak once per rung"
            />
          </span>
          <span className="mt-1 block text-xs font-normal normal-case tracking-normal text-ink-muted">
            A rung can take neighbor leak one time. The offseason report still asks you to confirm before
            anything is written.
          </span>
        </span>
      </label>

      <div className="space-y-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          Custom milestones
        </p>
        <p className="text-xs text-ink-muted">
          Add your own recipes below. A nation takes the highest rung it has earned. Rung 0 grants
          nothing. Last X is the remaining field on the final stage&apos;s winners tree. Youth recipes
          ignore senior events, and senior recipes ignore U18 and U21. The offseason report still asks
          you to confirm before anything is written.
        </p>
        {customs.length ? (
          <ul className="space-y-2">{customs.map((field) => renderMilestoneRow(field, { removable: true }))}</ul>
        ) : (
          <p className="text-sm text-ink-muted">No custom milestones yet.</p>
        )}
        {adding ? (
          <div className="flex flex-wrap items-end gap-2 border border-rule bg-paper-deep px-3 py-2">
            <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
              <span className="inline-flex items-center gap-1">
                Recipe
                <HelpTip
                  content="The result that earns this milestone. Pick one recipe, then set its knobs. Compound combines at least two existing custom milestones. Example: a clubs recipe can require a nation to place a club in a named event."
                  label="About milestone recipe"
                />
              </span>
              <select
                aria-label="New milestone kind"
                className={fieldClass}
                disabled={busy}
                value={newKind}
                onChange={(event) => changeKind(event.target.value)}
              >
                {kinds.map((kind) => (
                  <option key={kind.id} value={kind.id}>
                    {kind.label}
                  </option>
                ))}
              </select>
            </label>
            {newKind === 'compound' ? (
              <div className="basis-full space-y-2 border-t border-rule pt-2">
                <p className="text-xs text-ink-muted">
                  Choose at least 2 existing custom conditions. This group is met by any selected condition,
                  or by N of M conditions.
                </p>
                {customs.filter((row) => row.kind !== 'compound').length ? (
                  <div className="flex flex-wrap gap-2">
                    {customs
                      .filter((row) => row.kind !== 'compound')
                      .map((row) => (
                        <label
                          key={row.key}
                          className="flex items-center gap-2 border border-rule px-2 py-1 text-xs text-ink"
                        >
                          <input
                            type="checkbox"
                            checked={compoundKeys.includes(row.key)}
                            onChange={(event) =>
                              setCompoundKeys((current) =>
                                event.target.checked
                                  ? [...current, row.key]
                                  : current.filter((key) => key !== row.key),
                              )
                            }
                          />
                          {row.label}
                        </label>
                      ))}
                  </div>
                ) : (
                  <p className="text-xs text-ink-muted">Add 2 custom milestones first.</p>
                )}
                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                    <span className="inline-flex items-center gap-1">
                      Operator
                      <HelpTip
                        content="Any: the compound is met when at least one selected condition is met. N of M: the compound is met only when the required number of selected conditions are met. Example: N of M with required 2 needs two of the checked conditions."
                        label="About compound operator"
                      />
                    </span>
                    <select
                      aria-label="Compound milestone operator"
                      className={fieldClass}
                      value={compoundOperator}
                      onChange={(event) => setCompoundOperator(event.target.value)}
                    >
                      <option value="any">Any</option>
                      <option value="n_of">N of M</option>
                    </select>
                  </label>
                  {compoundOperator === 'n_of' ? (
                    <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                      <span className="inline-flex items-center gap-1">
                        Required
                        <HelpTip
                          content="How many of the selected conditions must be true for N of M. Example: 2 means two of the checked conditions must be met."
                          label="About required compound conditions"
                        />
                      </span>
                      <input
                        aria-label="Required compound conditions"
                        type="number"
                        min="1"
                        max={Math.max(1, compoundKeys.length)}
                        className={`w-24 ${fieldClass}`}
                        value={compoundRequired}
                        onChange={(event) => setCompoundRequired(event.target.value)}
                      />
                    </label>
                  ) : null}
                </div>
              </div>
            ) : null}
            {(kinds.find((kind) => kind.id === newKind)?.knobs || []).map((knob) =>
              knob.type === 'select' ? (
                <label
                  key={knob.key}
                  className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint"
                >
                  {knob.label}
                  <select
                    aria-label={knob.label}
                    className={fieldClass}
                    disabled={busy}
                    value={knobValues[knob.key] ?? ''}
                    onChange={(event) =>
                      setKnobValues((current) => ({ ...current, [knob.key]: event.target.value }))
                    }
                  >
                    {(knob.options || []).map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <label
                  key={knob.key}
                  className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint"
                >
                  {knob.label}
                  <input
                    aria-label={knob.label}
                    type="number"
                    min={knob.min}
                    max={knob.max}
                    className={`w-28 ${fieldClass}`}
                    disabled={busy}
                    value={knobValues[knob.key] ?? ''}
                    placeholder={knob.optional ? 'Any' : undefined}
                    onChange={(event) =>
                      setKnobValues((current) => ({ ...current, [knob.key]: event.target.value }))
                    }
                  />
                </label>
              ),
            )}
            {showDeepPlaceHint ? (
              <p className="basis-full text-xs text-ink-muted" role="note">
                Place above 4 needs a completed final-stage winners bracket (deep finishes past
                podium). If the field is incomplete, use Reach last X instead.
              </p>
            ) : null}
            <label className="flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
              <span className="inline-flex items-center gap-1">
                Rung
                <HelpTip
                  content="Baseball-quality tier this milestone grants. A nation keeps the highest rung it has earned. Rung 0 grants nothing. Example: rung 4 is higher than rung 2, so a nation that has both stays at 4."
                  label="About milestone rung"
                />
              </span>
              <select
                aria-label="New milestone rung"
                className={`w-24 ${fieldClass}`}
                disabled={busy}
                value={newRung}
                onChange={(event) => setNewRung(event.target.value)}
              >
                {RUNG_OPTIONS.map((rung) => (
                  <option key={rung} value={rung}>
                    {rung}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="border border-ink bg-ink px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-paper"
              disabled={busy}
              onClick={submitAdd}
            >
              Add
            </button>
            <button
              type="button"
              className="border border-rule px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-muted"
              disabled={busy}
              onClick={() => setAdding(false)}
            >
              Cancel
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="border border-rule px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink hover:border-rule-strong"
            disabled={busy || kinds.length === 0}
            onClick={openAdd}
          >
            Add milestone
          </button>
        )}
      </div>
      {error ? <p className="text-xs text-danger">{error}</p> : null}
    </div>
  )
}
