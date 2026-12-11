/*
 * FILE GUIDE — StandingsBarEditor.jsx
 * What this is: Live standings-bar editor for a club or national team.
 * What the user sees: A preview row, ordered bar colors, background, text, and reset.
 * API endpoints: None — the parent Edit Team form saves standings_bar.
 */
import { ActionButton, Field, TextInput } from './AuthoringKit.jsx'
import { defaultStandingsBar, getBrandRowStyle, normalizeHexColor } from '../lib/format.js'

const STRIPE = 7
const FALLBACK_ADD = ['#FFFFFF', '#000000', '#C0C0C0', '#808080']

function displayedBar(value, source) {
  return value || defaultStandingsBar(source)
}

function colorInputValue(hex) {
  return normalizeHexColor(hex) || '#000000'
}

function ColorHex({ label, value, onChange }) {
  return (
    <div className="flex items-end gap-2">
      <label className="block space-y-1">
        <span className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">{label}</span>
        <input
          type="color"
          aria-label={`${label} picker`}
          value={colorInputValue(value)}
          onChange={(event) => onChange(event.target.value)}
          className="h-9 w-12 cursor-pointer border border-rule bg-paper-raised"
        />
      </label>
      <Field label="Hex" className="min-w-0 flex-1">
        <TextInput
          value={value}
          spellCheck={false}
          onChange={(event) => onChange(event.target.value)}
          aria-label={`${label} hex`}
        />
      </Field>
    </div>
  )
}

/**
 * Draft standings bar with a preview that uses the same paint as league tables.
 */
export function StandingsBarEditor({
  abbreviation = '',
  name = '',
  logoPath = '',
  colorPrimary = '',
  colorSecondary = '',
  value = null,
  onChange,
}) {
  const source = {
    logo_path: logoPath,
    color_primary: colorPrimary,
    color_secondary: colorSecondary,
  }
  const bar = displayedBar(value, source)
  const previewEntity = {
    abbreviation,
    name,
    logo_path: logoPath,
    color_primary: colorPrimary,
    color_secondary: colorSecondary,
    standings_bar: value,
  }
  const previewStyle = getBrandRowStyle(previewEntity)
  const usingDefault = value == null

  function commit(next) {
    onChange(next)
  }

  function editFromDisplayed(mutator) {
    commit(mutator({ ...bar, bars: [...bar.bars] }))
  }

  function updateBarColor(index, hex) {
    editFromDisplayed((draft) => {
      const bars = [...draft.bars]
      bars[index] = hex
      return { ...draft, bars }
    })
  }

  function moveBar(index, delta) {
    const nextIndex = index + delta
    if (nextIndex < 0 || nextIndex >= bar.bars.length) {
      return
    }
    editFromDisplayed((draft) => {
      const bars = [...draft.bars]
      const [moved] = bars.splice(index, 1)
      bars.splice(nextIndex, 0, moved)
      return { ...draft, bars }
    })
  }

  function removeBar(index) {
    if (bar.bars.length <= 1) {
      return
    }
    editFromDisplayed((draft) => ({
      ...draft,
      bars: draft.bars.filter((_, barIndex) => barIndex !== index),
    }))
  }

  function addBar() {
    if (bar.bars.length >= 4) {
      return
    }
    const used = new Set(bar.bars.map((hex) => normalizeHexColor(hex)).filter(Boolean))
    const nextColor = FALLBACK_ADD.find((hex) => !used.has(hex)) || '#FFFFFF'
    editFromDisplayed((draft) => ({ ...draft, bars: [...draft.bars, nextColor] }))
  }

  return (
    <div className="space-y-4 md:col-span-2 border border-rule bg-paper p-4">
      <div>
        <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Standings bar</p>
        <p className="mt-1 text-sm text-ink-muted">
          {usingDefault
            ? 'Using the logo palette. Edit any color to save a custom bar.'
            : 'Custom bar. Reset returns to the logo palette.'}
        </p>
      </div>

      <div className="overflow-hidden border border-rule" style={previewStyle} data-testid="standings-bar-preview">
        <div
          className="flex items-center gap-6 py-2.5 pr-3 text-sm font-bold"
          style={{
            paddingLeft: `calc(0.75rem + ${bar.bars.length * STRIPE}px)`,
            color: 'inherit',
          }}
        >
          <span className="font-mono tracking-wide">{abbreviation || 'ABC'}</span>
          <span style={{ color: 'inherit' }}>{name || 'Club name'}</span>
          <span className="tabular-nums">81-81</span>
        </div>
      </div>

      <div className="space-y-3">
        {bar.bars.map((hex, index) => (
          <div key={`bar-${index}`} className="flex flex-wrap items-end gap-2">
            <div className="min-w-[16rem] flex-1">
              <ColorHex label={`Bar ${index + 1}`} value={hex} onChange={(next) => updateBarColor(index, next)} />
            </div>
            <div className="flex gap-2 pb-0.5">
              <ActionButton type="button" onClick={() => moveBar(index, -1)} disabled={index === 0}>
                Up
              </ActionButton>
              <ActionButton
                type="button"
                onClick={() => moveBar(index, 1)}
                disabled={index === bar.bars.length - 1}
              >
                Down
              </ActionButton>
              <ActionButton type="button" onClick={() => removeBar(index)} disabled={bar.bars.length <= 1}>
                Remove
              </ActionButton>
            </div>
          </div>
        ))}
        <ActionButton type="button" onClick={addBar} disabled={bar.bars.length >= 4}>
          Add bar
        </ActionButton>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <ColorHex
          label="Background"
          value={bar.background}
          onChange={(hex) => editFromDisplayed((draft) => ({ ...draft, background: hex }))}
        />
        <ColorHex
          label="Text"
          value={bar.text}
          onChange={(hex) => editFromDisplayed((draft) => ({ ...draft, text: hex }))}
        />
      </div>

      <ActionButton type="button" onClick={() => commit(null)} disabled={usingDefault}>
        Reset to logo default
      </ActionButton>
    </div>
  )
}
