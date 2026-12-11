/*
 * FILE GUIDE — playerCreate.js
 * What this is: Payload and checks for the compact player create form.
 * API endpoints: POST /api/players
 */

import { PLAYER_POSITIONS } from './playerDirectory.js'

export function formFromPlayerClone(data = {}) {
  return {
    name: data?.name || '',
    position: data?.position || '',
    team_id: data?.team_id != null && data.team_id !== '' ? String(data.team_id) : '',
    age: data?.age != null && data.age !== '' ? String(data.age) : '',
  }
}

export function buildPlayerCreatePayload(form) {
  const teamRaw = form?.team_id
  const teamId = teamRaw === '' || teamRaw == null ? null : Number(teamRaw)
  return {
    name: String(form?.name || '').trim(),
    position: String(form?.position || '').trim(),
    team_id: Number.isFinite(teamId) ? teamId : null,
    age: Number(form?.age),
  }
}

export function validatePlayerCreateForm(form) {
  const name = String(form?.name || '').trim()
  if (!name) return 'Name is required.'
  const position = String(form?.position || '').trim()
  if (!PLAYER_POSITIONS.includes(position)) return 'Position is required.'
  const age = Number(form?.age)
  if (!Number.isInteger(age) || age < 15 || age > 60) {
    return 'Age must be between 15 and 60.'
  }
  return null
}
