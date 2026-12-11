/*
 * FILE GUIDE — TiebreakerCriteriaEditor.jsx
 * What this is: Ordered criterion list + presets for pool/Swiss/league ties (SIM-214 / SIM-416).
 * What the user sees: Default / No Games presets and an editable ladder of tiebreaker rules.
 * API endpoints: None; parent stores ids on stage.config / playoff.tiebreakers
 */
import { ActionButton, Field, SelectInput } from './AuthoringKit.jsx'
import {
  PRESET_DEFAULT_CRITERIA,
  TIEBREAKER_CRITERIA,
  TIEBREAKER_PRESETS,
  normalizeTiebreakerList,
} from '../lib/tiebreakerCriteria.js'

const LABEL_BY_ID = Object.fromEntries(TIEBREAKER_CRITERIA.map((row) => [row.id, row.label]))

function listsEqual(left, right) {
  if (!left || !right || left.length !== right.length) {
    return false
  }
  return left.every((id, index) => id === right[index])
}

/** React component: Tiebreaker Criteria Editor. */
export function TiebreakerCriteriaEditor({ value, onChange, disabled = false }) {
  const criteria = normalizeTiebreakerList(value)
  const usingDefaultAuto = criteria == null
  const displayCriteria = usingDefaultAuto ? PRESET_DEFAULT_CRITERIA : criteria
  const availableToAdd = TIEBREAKER_CRITERIA.filter((row) => !displayCriteria.includes(row.id))

  function applyPreset(preset) {
    onChange(preset.criteria == null ? null : [...preset.criteria])
  }

  function move(index, delta) {
    const base = usingDefaultAuto ? [...PRESET_DEFAULT_CRITERIA] : criteria.slice()
    const nextIndex = index + delta
    if (nextIndex < 0 || nextIndex >= base.length) {
      return
    }
    const [row] = base.splice(index, 1)
    base.splice(nextIndex, 0, row)
    onChange(base)
  }

  function removeAt(index) {
    const base = usingDefaultAuto ? [...PRESET_DEFAULT_CRITERIA] : criteria.slice()
    const next = base.filter((_, rowIndex) => rowIndex !== index)
    onChange(next.length ? next : null)
  }

  function addCriterion(id) {
    if (!id) {
      return
    }
    const base = usingDefaultAuto ? [...PRESET_DEFAULT_CRITERIA] : criteria.slice()
    if (base.includes(id)) {
      return
    }
    onChange([...base, id])
  }

  return (
    <div className="space-y-3 rounded-xl border border-rule bg-paper-raised/60 p-3">
      <div>
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">
          Tiebreakers
        </p>
        <p className="mt-1 text-[11px] leading-5 text-ink-muted">
          Ordered list when teams finish with the same record. Default is Mini Table → H2H →
          Tiebreaker games (also used when the key is omitted).
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {TIEBREAKER_PRESETS.map((preset) => {
          const active =
            preset.id === 'default'
              ? usingDefaultAuto || listsEqual(criteria, preset.criteria)
              : !usingDefaultAuto && listsEqual(criteria, preset.criteria)
          return (
            <ActionButton
              key={preset.id}
              type="button"
              tone={active ? 'accent' : 'default'}
              disabled={disabled}
              title={preset.hint}
              onClick={() => applyPreset(preset)}
            >
              {preset.label}
            </ActionButton>
          )
        })}
      </div>

      {usingDefaultAuto ? (
        <p className="text-xs text-ink-muted">
          Using Default ladder (no tiebreakers key saved): Mini Table → H2H → Tiebreaker games.
        </p>
      ) : null}

      <div className="space-y-2">
        {displayCriteria.map((id, index) => (
          <div
            key={`${id}-${index}`}
            className="flex flex-wrap items-center gap-2 rounded-lg border border-rule bg-paper px-3 py-2"
          >
            <span className="w-6 text-xs text-ink-faint">{index + 1}.</span>
            <span className="min-w-0 flex-1 text-sm text-ink">{LABEL_BY_ID[id] || id}</span>
            <ActionButton type="button" disabled={disabled || index === 0} onClick={() => move(index, -1)}>
              Up
            </ActionButton>
            <ActionButton
              type="button"
              disabled={disabled || index === displayCriteria.length - 1}
              onClick={() => move(index, 1)}
            >
              Down
            </ActionButton>
            <ActionButton type="button" tone="danger" disabled={disabled} onClick={() => removeAt(index)}>
              Remove
            </ActionButton>
          </div>
        ))}
      </div>

      {availableToAdd.length ? (
        <Field label="Add criterion" hint="Appends to the end of the ladder">
          <SelectInput
            value=""
            disabled={disabled}
            onChange={(event) => {
              addCriterion(event.target.value)
              event.target.value = ''
            }}
          >
            <option value="">Choose…</option>
            {availableToAdd.map((row) => (
              <option key={row.id} value={row.id}>
                {row.label}
              </option>
            ))}
          </SelectInput>
        </Field>
      ) : null}
    </div>
  )
}

export default TiebreakerCriteriaEditor