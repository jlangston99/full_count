/*
 * FILE GUIDE — playerSkillsForm.js
 * What this is: Shared helpers for the player skills edit form (SIM-257).
 * What the user sees: N/A — validates ratings before PATCH /api/players/:id/skills.
 * API endpoints: Mirrors backend skill range rules (1 … player max_pot, capped 20–99).
 */

export const HITTER_SKILLS = ['contact', 'power', 'eye', 'speed', 'defense']
export const PITCHER_SKILLS = ['stuff', 'control', 'velocity', 'stamina', 'defense']
export const FIELDING_SUBSKILLS = ['field_range', 'arm', 'glove']

/**
 * Effective skill ceiling for a player (matches backend updates.py).
 */
export function skillMaxPot(playerMaxPot) {
  const raw = Number(playerMaxPot)
  const base = Number.isFinite(raw) && raw > 0 ? raw : 80
  return Math.max(20, Math.min(99, base))
}

/**
 * Skill field keys for a position (pitcher vs hitter vs two-way).
 */
export function skillFieldsForPosition(position, isPitcherFn, isTwoWay = false) {
  const main = isTwoWay
    ? [...new Set([...HITTER_SKILLS, ...PITCHER_SKILLS])]
    : isPitcherFn(position)
      ? PITCHER_SKILLS
      : HITTER_SKILLS
  return [...main, ...FIELDING_SUBSKILLS]
}

/**
 * Map a skills_history row into controlled string inputs.
 */
export function skillsFormFromRow(row) {
  const fields = [...new Set([...HITTER_SKILLS, ...PITCHER_SKILLS, ...FIELDING_SUBSKILLS])]
  return fields.reduce(
    (form, field) => {
      form[field] = row[field] != null ? String(row[field]) : ''
      return form
    },
    { season: row.season != null ? String(row.season) : '' },
  )
}

/**
 * Validate one raw skill input. Empty clears the rating (null), except defense.
 */
export function validateSkillField(field, raw, maxPot) {
  const value = raw == null ? '' : String(raw).trim()
  if (value === '') {
    if (field === 'defense') {
      return `Defense must be an integer between 1 and ${maxPot}.`
    }
    return null
  }
  if (!/^-?\d+$/.test(value)) {
    return `${field} must be an integer between 1 and ${maxPot}.`
  }
  const parsed = Number.parseInt(value, 10)
  if (parsed < 1 || parsed > maxPot) {
    return `${field} must be between 1 and ${maxPot}.`
  }
  return null
}

/**
 * Validate the active skills form. Returns fieldErrors map + summary message.
 */
export function validatePlayerSkillsForm(form, skillFields, maxPot) {
  const fieldErrors = {}
  if (!form) {
    return {
      ok: false,
      fieldErrors,
      message: 'No skill snapshot loaded.',
    }
  }

  const seasonRaw = String(form.season ?? '').trim()
  if (!seasonRaw || !/^-?\d+$/.test(seasonRaw)) {
    fieldErrors.season = 'Season is required.'
  }

  for (const field of skillFields) {
    const error = validateSkillField(field, form[field], maxPot)
    if (error) {
      fieldErrors[field] = error
    }
  }

  const keys = Object.keys(fieldErrors)
  return {
    ok: keys.length === 0,
    fieldErrors,
    message: keys.length
      ? `Fix ${keys.length} invalid ${keys.length === 1 ? 'value' : 'values'} before saving.`
      : null,
  }
}

/**
 * Build PATCH payload from the form (null for cleared optional skills).
 */
export function buildSkillsPayload(form, skillFields) {
  return {
    season: Number(form.season),
    ...skillFields.reduce((body, field) => {
      const value = String(form[field] ?? '').trim()
      body[field] = value === '' ? null : Number.parseInt(value, 10)
      return body
    }, {}),
  }
}
