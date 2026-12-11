/*
 * FILE GUIDE — TeamLocationFields.jsx
 * What this is: Searchable Country + City catalog fields for club authoring.
 * What the user sees: Typeahead country (256 nations) and city (geography), with
 *   city-first selection auto-filling country as "<city>, <country abr>".
 * API endpoints: GET /api/nations, GET /api/geography/cities
 */
import { useMemo, useState } from 'react'

import { Field, SearchableSelect } from './AuthoringKit.jsx'
import { useJson } from '../lib/api.js'
import { useDebouncedValue } from '../lib/useDebouncedValue.js'

/**
 * Country + City searchable selects backed by the 256-nation / geography catalogs.
 */
export function TeamLocationFields({
  country,
  city,
  onCountryChange,
  onCityChange,
  countryHint = null,
  cityHint = null,
  showCountry = true,
  showCity = true,
  disabled = false,
  countryDisabled = false,
}) {
  const nationsQuery = useJson('/api/nations')
  const [citySearch, setCitySearch] = useState('')
  const debouncedCitySearch = useDebouncedValue(citySearch, 250)

  const countryOptions = useMemo(() => {
    const rows = nationsQuery.data || []
    return rows
      .map((nation) => {
        const name = nation?.name
        if (!name) return null
        const abbr = nation.abbreviation || ''
        return {
          value: name,
          label: abbr ? `${name} (${abbr})` : name,
          country_abbreviation: abbr,
        }
      })
      .filter(Boolean)
      .sort((a, b) => a.value.localeCompare(b.value))
  }, [nationsQuery.data])

  const citiesPath = useMemo(() => {
    if (country) {
      return `/api/geography/cities?country=${encodeURIComponent(country)}`
    }
    const needle = debouncedCitySearch.trim()
    if (needle.length >= 2) {
      return `/api/geography/cities?q=${encodeURIComponent(needle)}&limit=80`
    }
    return null
  }, [country, debouncedCitySearch])

  const citiesQuery = useJson(citiesPath)

  const cityOptions = useMemo(() => {
    const rows = citiesQuery.data || []
    return rows.map((row) => ({
      value: row.city,
      label: row.label || (row.country_abbreviation ? `${row.city}, ${row.country_abbreviation}` : `${row.city}, ${row.country}`),
      country: row.country,
      country_abbreviation: row.country_abbreviation || '',
    }))
  }, [citiesQuery.data])

  function handleCountryChange(nextCountry) {
    onCountryChange(nextCountry || '')
  }

  function handleCityChange(nextCity, option) {
    onCityChange(nextCity || '')
    if (nextCity && option?.country && option.country !== country) {
      onCountryChange(option.country)
    }
  }

  return (
    <>
      {showCountry ? (
      <Field label="Country" hint={countryHint || 'Searchable catalog (not free text)'}>
        <SearchableSelect
          value={country || ''}
          options={countryOptions}
          onChange={handleCountryChange}
          placeholder="Search countries…"
          emptyMessage={
            nationsQuery.error
              ? 'Could not load countries — restart backend'
              : nationsQuery.loading
                ? 'Loading countries…'
                : 'No matching countries'
          }
          disabled={disabled || countryDisabled}
        />
      </Field>
      ) : null}
      {showCity ? (
      <Field
        label="City"
        hint={cityHint || (country ? 'Filtered by country · searchable' : 'Search all cities — selecting fills country')}
      >
        <SearchableSelect
          value={city || ''}
          options={cityOptions}
          onChange={handleCityChange}
          onQueryChange={setCitySearch}
          placeholder={country ? 'Search cities…' : 'Type at least 2 letters…'}
          emptyMessage={
            citiesQuery.error
              ? 'Could not load cities — restart backend'
              : citiesQuery.loading
                ? 'Loading cities…'
                : country
                  ? 'No matching cities'
                  : debouncedCitySearch.trim().length < 2
                    ? 'Type to search all cities'
                    : 'No matching cities'
          }
          disabled={disabled}
        />
      </Field>
      ) : null}
    </>
  )
}
