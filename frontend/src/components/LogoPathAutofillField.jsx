/*
 * FILE GUIDE — LogoPathAutofillField.jsx
 * What this is: Logo path input with debounced disk-match autofill for create forms.
 * What the user sees: Logo path field that fills when a matching PNG exists, plus a tiny preview.
 * API endpoints: GET /api/logos/resolve
 */
import { useEffect, useRef } from 'react'

import { TextInput } from './AuthoringKit.jsx'
import LogoBadge from './LogoBadge.jsx'
import { getJson } from '../lib/api.js'
import { useDebouncedValue } from '../lib/useDebouncedValue.js'

function shouldLookup(name, nickOrAbbr) {
  const trimmedName = (name || '').trim()
  const trimmedNick = (nickOrAbbr || '').trim()
  return trimmedName.length >= 3 || Boolean(trimmedNick)
}

function buildResolveUrl(folder, name, nickOrAbbr) {
  const params = new URLSearchParams({ folder, name: (name || '').trim() })
  const nick = (nickOrAbbr || '').trim()
  if (nick) {
    if (folder === 'teams') {
      params.set('nick', nick)
    } else {
      params.set('abbreviation', nick)
    }
  }
  return `/api/logos/resolve?${params}`
}

/**
 * Logo path field that suggests a disk match as the user types name / nick / abbreviation.
 * Never overwrites a path the user typed; clearing the field re-enables suggestions.
 */
export function LogoPathAutofillField({
  folder,
  name,
  nickOrAbbr = '',
  logoPath,
  colorPrimary = '',
  colorSecondary = '',
  onLogoPathChange,
  onColorPrimaryChange,
  onColorSecondaryChange,
  placeholder,
  disabled = false,
}) {
  const logoPathDirtyRef = useRef(Boolean((logoPath || '').trim()))
  const requestIdRef = useRef(0)
  const lookupKey = `${folder}|${name}|${nickOrAbbr}`
  const debouncedKey = useDebouncedValue(lookupKey, 300)

  useEffect(() => {
    if (logoPathDirtyRef.current || disabled) {
      return undefined
    }

    const [resolvedFolder, resolvedName, resolvedNick] = debouncedKey.split('|')
    if (!shouldLookup(resolvedName, resolvedNick)) {
      return undefined
    }

    const requestId = ++requestIdRef.current
    let cancelled = false

    getJson(buildResolveUrl(resolvedFolder, resolvedName, resolvedNick))
      .then((result) => {
        if (cancelled || requestId !== requestIdRef.current || logoPathDirtyRef.current) {
          return
        }
        if (result?.logo_path) {
          onLogoPathChange(result.logo_path)
          if (!(colorPrimary || '').trim() && result.color_primary && onColorPrimaryChange) {
            onColorPrimaryChange(result.color_primary)
          }
          if (!(colorSecondary || '').trim() && result.color_secondary && onColorSecondaryChange) {
            onColorSecondaryChange(result.color_secondary)
          }
          return
        }
        onLogoPathChange('')
      })
      .catch(() => {})

    return () => {
      cancelled = true
    }
  }, [
    debouncedKey,
    disabled,
    colorPrimary,
    colorSecondary,
    onLogoPathChange,
    onColorPrimaryChange,
    onColorSecondaryChange,
  ])

  function handleLogoPathChange(event) {
    const value = event.target.value
    logoPathDirtyRef.current = value.trim().length > 0
    onLogoPathChange(value)
  }

  const previewEntity = (logoPath || '').trim()
    ? { name: (name || '').trim() || 'Logo', logo_path: logoPath }
    : null

  return (
    <div className="flex items-start gap-3">
      {previewEntity ? (
        <LogoBadge entity={previewEntity} logoPath={logoPath} size="sm" shape="rounded-lg" />
      ) : null}
      <div className="min-w-0 flex-1">
        <TextInput
          value={logoPath}
          onChange={handleLogoPathChange}
          placeholder={placeholder}
          disabled={disabled}
        />
      </div>
    </div>
  )
}
