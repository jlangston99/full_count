/*
 * FILE GUIDE — nationCreate.js
 * What this is: Payload and checks for the compact nation create form.
 * API endpoints: POST /api/nations
 */

export function formFromNationClone(data = {}) {
  return {
    name: data?.name || '',
    abbreviation: data?.abbreviation || '',
    baseball_quality: data?.baseball_quality != null ? String(data.baseball_quality) : '0',
  }
}

export function buildNationCreatePayload(form) {
  const payload = {
    name: String(form?.name || '').trim(),
    baseball_quality: Number(form?.baseball_quality ?? 0),
  }
  const abbreviation = String(form?.abbreviation || '').trim()
  if (abbreviation) {
    payload.abbreviation = abbreviation
  }
  return payload
}

export function validateNationCreateForm(form, { profileMatched = false } = {}) {
  const name = String(form?.name || '').trim()
  if (!name) return 'Name is required.'
  const abbreviation = String(form?.abbreviation || '').trim()
  if (!profileMatched && !abbreviation) {
    return 'Abbreviation is required unless the name matches a geography profile.'
  }
  const quality = Number(form?.baseball_quality)
  if (!Number.isInteger(quality) || quality < 0 || quality > 6) {
    return 'Baseball quality must be between 0 and 6.'
  }
  return null
}
