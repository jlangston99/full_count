/*
 * FILE GUIDE — OneNtPerYearSetting.jsx
 * What this is: Commissioner control for how dual-eligible players switch national teams.
 * What the user sees: One rule at a time (Off, by year, cooldown, lifetime, until age, max switches).
 *   The number box shows only for the rule that uses it.
 * API endpoints: GET /api/world/status, PATCH /api/world/settings
 */
import { useEffect, useState } from 'react'

import { HelpTip } from './AuthoringKit.jsx'
import { patchJson, useJson } from '../lib/api.js'

const MODES = [
  { value: 'off', label: 'Off' },
  { value: 'season', label: 'By year' },
  { value: 'cooldown', label: 'Cooldown of x years' },
  { value: 'lifetime', label: 'For life' },
  { value: 'until_age', label: 'Until age y' },
  { value: 'max_switches', label: 'Z lifetime switches' },
]

const PARAMS = {
  cooldown: { label: 'Years after an appearance', min: 1, fallback: 1 },
  until_age: { label: 'Lock at age', min: 1, fallback: 25 },
  max_switches: { label: 'Lifetime switches', min: 0, fallback: 1 },
}

const HELP = {
  off: 'Dual-eligible players can play both nations any time. Birth and heritage stay on the card.',
  season: 'One national team per season. The lock clears next year. This is the default.',
  cooldown: 'After a cup for one nation, the other nation waits that many full seasons. Playing the same nation again does not restart it.',
  lifetime: 'The first national-team appearance locks that nation for the rest of the career.',
  until_age: 'Free to switch, including in the same year, until this age. From then on, the last nation is for life.',
  max_switches: 'A switch counts when consecutive national-team seasons are different nations. After that many, the current nation is for life. Zero is the same as for life.',
}

/**
 * SIM-303 switch rule. One mode at a time. Default is by year.
 */
export default function OneNtPerYearSetting() {
  const world = useJson('/api/world/status')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [draftParam, setDraftParam] = useState(null)
  const mode = MODES.some((item) => item.value === world.data?.active?.nt_switch_mode)
    ? world.data.active.nt_switch_mode
    : 'season'
  const paramSpec = PARAMS[mode]
  const storedParam = world.data?.active?.nt_switch_param
  const parsedParam = Number(storedParam)
  const paramValue = paramSpec
    ? Number.isFinite(parsedParam) && parsedParam >= paramSpec.min
      ? parsedParam
      : paramSpec.fallback
    : ''

  useEffect(() => {
    setDraftParam(null)
  }, [mode, storedParam])

  if (!world.data?.has_active) {
    return null
  }

  async function save(nextMode, nextParam) {
    setBusy(true)
    setError(null)
    const body = { nt_switch_mode: nextMode }
    if (PARAMS[nextMode]) {
      body.nt_switch_param = nextParam
    }
    try {
      await patchJson('/api/world/settings', body)
      world.reload()
    } catch (err) {
      setError(err?.message || 'Could not save the national-team switch rule.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3 flex max-w-xl flex-col gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
      <label className="flex flex-col gap-1">
        <span className="inline-flex items-center gap-1">
          National team switching
          <HelpTip
            content="Off: a dual-eligible player can play both nations any time. By year: one nation per season, then the lock clears. Cooldown of x years: after a cup for one nation, the other waits that many full seasons. For life: the first appearance locks that nation. Until age y: free to switch until that age, then the last nation is for life. Z lifetime switches: after that many nation changes, the current nation is for life. Zero switches is the same as for life."
            label="About national team switching"
          />
        </span>
        <select
          aria-label="National team switching"
          value={mode}
          disabled={busy}
          onChange={(event) => {
            const nextMode = event.target.value
            const nextSpec = PARAMS[nextMode]
            save(nextMode, nextSpec ? nextSpec.fallback : undefined)
          }}
          className="max-w-xs border border-rule bg-paper-raised px-2 py-1.5 text-sm font-medium normal-case tracking-normal text-ink outline-none focus:border-ink"
        >
          {MODES.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
      </label>
      {paramSpec ? (
        <label className="flex flex-col gap-1">
          <span className="inline-flex items-center gap-1">
            {paramSpec.label}
            <HelpTip
              content="Cooldown example: 2 means the other nation waits two full seasons. Until-age example: 25 means switching stays open through age 24. Lifetime-switch example: 1 allows one nation change, then locks the current nation."
              label="About the switch number"
            />
          </span>
          <input
            aria-label={paramSpec.label}
            type="number"
            min={paramSpec.min}
            step={1}
            value={draftParam ?? paramValue}
            disabled={busy}
            onChange={(event) => setDraftParam(event.target.value)}
            onBlur={() => {
              if (draftParam === null) return
              const next = Number(draftParam)
              if (!Number.isInteger(next) || next < paramSpec.min) {
                setDraftParam(null)
                return
              }
              if (next === paramValue) {
                setDraftParam(null)
                return
              }
              save(mode, next)
            }}
            className="max-w-[8rem] border border-rule bg-paper-raised px-2 py-1.5 text-sm font-medium normal-case tracking-normal text-ink outline-none focus:border-ink"
          />
        </label>
      ) : null}
      <span className="text-xs font-normal normal-case tracking-normal text-ink-muted">{HELP[mode]}</span>
      {error ? <span className="text-xs font-normal normal-case tracking-normal text-warning">{error}</span> : null}
    </div>
  )
}
