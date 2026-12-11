/*
 * FILE GUIDE — youthTournamentTemplates.js
 * What this is: Authorable U18 and U21 tournament starters (SIM-228).
 * What the user sees: A template menu on Create Tournament. There is no U15.
 * API endpoints: Values are sent as age_band on POST /api/tournaments.
 */

export const YOUTH_AGE_BANDS = [
  { value: '', label: 'Open (no age limit)' },
  { value: 'u18', label: 'U18' },
  { value: 'u21', label: 'U21' },
]

export const YOUTH_TOURNAMENT_TEMPLATES = [
  {
    id: 'u18',
    label: 'U18 template',
    age_band: 'u18',
    name: 'WorldWide Fight',
    abbreviation: 'WWF',
    phase: 'intl_phase_ii',
    recurrence_years: '2',
    prestige: '6',
  },
  {
    id: 'u21',
    label: 'U21 template',
    age_band: 'u21',
    name: 'U21 World Cup',
    abbreviation: 'U21',
    phase: 'intl_phase_ii',
    recurrence_years: '2',
    prestige: '7',
  },
]

/**
 * Apply a youth template onto the authoring form.
 * A blank template clears the age band and leaves the rest of the form alone.
 */
export function applyYouthTemplate(info, template) {
  if (!template) {
    return { ...info, age_band: '' }
  }
  return {
    ...info,
    name: String(info.name || '').trim() ? info.name : template.name,
    abbreviation: template.abbreviation,
    type: 'international',
    team_source: 'national',
    age_band: template.age_band,
    phase: info.phase || template.phase,
    is_recurring: true,
    recurrence_years: template.recurrence_years,
    prestige: template.prestige,
  }
}

export function ageBandLabel(ageBand) {
  const match = YOUTH_AGE_BANDS.find((option) => option.value === ageBand)
  if (!match || !match.value) return ''
  return match.label
}
