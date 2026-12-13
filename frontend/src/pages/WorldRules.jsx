/*
 * FILE GUIDE — WorldRules.jsx
 * What this is: Commissioner editor for the world default on-field rule pack.
 * What the user sees: Presets and rule fields. New leagues copy this pack when they do not set their own.
 * API endpoints: GET /api/world/rule-pack, GET /api/world/status, PATCH /api/world/settings
 */
import { useEffect, useState } from 'react'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import BqSpreadSetting from '../components/BqSpreadSetting.jsx'
import OneNtPerYearSetting from '../components/OneNtPerYearSetting.jsx'
import { ActionButton, HelpTip, StatusBanner } from '../components/AuthoringKit.jsx'
import { RulePackFields } from '../components/RulePackFields.jsx'
import { patchJson, refreshAfterSim, useApiAction, useJson } from '../lib/api.js'
import { rulePackFormFields, rulePackToApi } from '../lib/rulePack.js'

/**
 * Big XII stays off until the commissioner checks it. Save-on-toggle for the ladder.
 */
function BigXiiSetting() {
  const world = useJson('/api/world/status')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const active = world.data?.active
  const enabled = Boolean(active?.wbl_enabled)
  const started = Boolean(active?.wbl_started)
  const season = active?.wbl_season

  if (!world.data?.has_active) {
    return null
  }

  async function save(nextEnabled) {
    setBusy(true)
    setNotice(null)
    try {
      const saved = await patchJson('/api/world/settings', { wbl_enabled: nextEnabled })
      refreshAfterSim()
      await world.reload()
      if (nextEnabled) {
        const year = saved.wbl_season || season
        setNotice({
          tone: 'success',
          title: 'Saved',
          message: year
            ? `Big XII Tables is on. The edition is seated for ${year}.`
            : 'Big XII Tables is on.',
        })
      } else {
        setNotice({
          tone: 'success',
          title: 'Saved',
          message: started
            ? 'Future editions will not be created. The year already on the calendar stays.'
            : 'Big XII Tables is off. It is not on the calendar.',
        })
      }
    } catch (error) {
      setNotice({
        tone: 'error',
        title: 'Save failed',
        message: error?.message || 'Could not save Big XII Tables.',
      })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Panel
      title="Big XII Tables"
      subtitle="National-team ladder. Off until you turn it on, so the first seating can use Elo that has history."
    >
      {notice ? <StatusBanner tone={notice.tone} message={notice.message} /> : null}
      <label className="flex items-center gap-3 text-sm font-medium text-ink">
        <input
          type="checkbox"
          aria-label="Big XII Tables"
          checked={enabled}
          disabled={busy || world.loading}
          onChange={(event) => save(event.target.checked)}
        />
        Big XII Tables
        <HelpTip
          content="On seats the national-team ladder. The first edition uses national Elo, and later years follow finish bands. Off stops future editions. A year already seated on the calendar stays."
          label="About Big XII Tables"
        />
      </label>
      <p className="mt-3 text-sm text-ink-muted">
        {enabled
          ? 'The ladder is on. The first edition is seated by national Elo. Later years follow finish bands. Turning this off stops future editions and leaves a year already on the calendar in place.'
          : started
            ? 'Future editions are not created. The year already on the calendar stays.'
            : 'The ladder is off. Calendar, directory, and the Big XII link stay empty until you turn this on.'}
        {season ? ` Next eligible season: ${season}.` : ''}
      </p>
    </Panel>
  )
}

function WorldRules() {
  const catalog = useJson('/api/world/rule-pack')
  const [pack, setPack] = useState(null)
  const [notice, setNotice] = useState(null)
  const saveAction = useApiAction((body) => patchJson('/api/world/settings', body))

  useEffect(() => {
    if (catalog.data?.pack) {
      setPack(rulePackFormFields(catalog.data.pack))
    }
  }, [catalog.data])

  async function handleSave(event) {
    event.preventDefault()
    setNotice(null)
    try {
      const saved = await saveAction.execute({ rule_pack: rulePackToApi(pack) })
      setPack(rulePackFormFields(saved.rule_pack))
      setNotice({
        tone: 'success',
        title: 'Saved',
        message: 'World default rules saved. New leagues pick these up unless they set their own.',
      })
    } catch (error) {
      setNotice({ tone: 'error', title: 'Save failed', message: error?.message || 'Could not save world rules.' })
    }
  }

  if (catalog.loading && !catalog.data) {
    return <LoadingState label="Loading world rules..." />
  }
  if (catalog.error) {
    return <ErrorState error={catalog.error} onRetry={catalog.reload} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Commissioner"
        title="World rules"
        subtitle="Defaults for new leagues and for tournaments that do not set their own pack. A tournament pack beats the league pack, which beats these defaults."
      />
      <BigXiiSetting />
      <Panel
        title="BQ growth"
        subtitle="Nation baseball quality (not the on-field rule pack). Freeze BQ or set Max climb to 0 to stop climbs. Only milestones you add apply unless you opt into built-ins. Confirm still gates the offseason write."
      >
        <BqSpreadSetting />
      </Panel>
      <Panel
        title="National team switching"
        subtitle="How dual-eligible players change nations."
      >
        <OneNtPerYearSetting />
      </Panel>
      <form onSubmit={handleSave} className="space-y-6">
        <Panel title="Default rule pack" subtitle="Presets fill every field. Saving writes the world default.">
          {notice ? <StatusBanner tone={notice.tone} message={notice.message} /> : null}
          {pack ? (
            <RulePackFields
              values={pack}
              onUpdate={(field, value) => setPack((current) => ({ ...(current || {}), [field]: value }))}
              onApply={(form) => setPack(form)}
            />
          ) : null}
          <div className="mt-4">
            <ActionButton type="submit" tone="accent" disabled={saveAction.loading || !pack}>
              {saveAction.loading ? 'Saving...' : 'Save world defaults'}
            </ActionButton>
          </div>
        </Panel>
      </form>
    </div>
  )
}

export default WorldRules
