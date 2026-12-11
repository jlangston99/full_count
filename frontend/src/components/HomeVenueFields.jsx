/*
 * FILE GUIDE — HomeVenueFields.jsx
 * What this is: Home-city editor for expansion, relocation, and team edit (SIM-241).
 * What the user sees: Own parks (one or more cities), opponent stadiums, or a neutral site.
 */
import { useMemo, useState } from 'react'

import { Field, SearchableSelect, SelectInput } from './AuthoringKit.jsx'
import { TeamLocationFields } from './TeamLocationFields.jsx'
import { useJson } from '../lib/api.js'

const POLICIES = [
  { id: 'own', label: 'Own parks' },
  { id: 'opponent', label: 'Opponent stadiums' },
  { id: 'neutral', label: 'Neutral site' },
]

/**
 * Country plus how the club hosts games: rotating cities, the opponent's park, or neutral.
 */
export function HomeVenueFields({
  country,
  cities,
  policy,
  ballparkIds = [],
  onCountryChange,
  onCitiesChange,
  onPolicyChange,
  onBallparkIdsChange = null,
  disabled = false,
}) {
  const [draftCity, setDraftCity] = useState('')
  const selected = policy || 'own'
  const cityList = cities || []
  const parksQuery = useJson(
    selected === 'own' ? `/api/parks?limit=200${country ? `&country=${encodeURIComponent(country)}` : ''}` : null,
    { deps: [country, selected] },
  )
  const parks = parksQuery.data || []
  const selectedParkIds = ballparkIds || []

  const parkOptions = useMemo(() => {
    const chosen = new Set(selectedParkIds.map(String))
    return parks
      .filter((park) => !chosen.has(String(park.id)))
      .map((park) => ({
        value: park.id,
        label: `${park.name} — ${park.city}`,
        city: park.city,
      }))
  }, [parks, selectedParkIds])

  const selectedParks = useMemo(
    () =>
      selectedParkIds.map((id) => {
        const park = parks.find((row) => String(row.id) === String(id))
        return park || { id, name: `Park ${id}`, city: '' }
      }),
    [parks, selectedParkIds],
  )

  function addCity(value) {
    const next = (value || '').trim()
    setDraftCity('')
    if (!next || cityList.includes(next)) {
      return
    }
    const nextCities = [...cityList, next]
    onCitiesChange(nextCities)
    if (!onBallparkIdsChange) {
      return
    }
    const matches = parks.filter((park) => park.city === next && (!country || park.country === country))
    const ids = [...selectedParkIds]
    for (const park of matches) {
      if (!ids.some((id) => String(id) === String(park.id))) {
        ids.push(park.id)
      }
    }
    if (ids.length !== selectedParkIds.length) {
      onBallparkIdsChange(ids)
    }
  }

  function removeCity(city) {
    onCitiesChange(cityList.filter((item) => item !== city))
    if (!onBallparkIdsChange) {
      return
    }
    const drop = new Set(parks.filter((park) => park.city === city).map((park) => String(park.id)))
    onBallparkIdsChange(selectedParkIds.filter((id) => !drop.has(String(id))))
  }

  function addPark(value) {
    if (!value || !onBallparkIdsChange) {
      return
    }
    const park = parks.find((row) => String(row.id) === String(value))
    if (!park || selectedParkIds.some((id) => String(id) === String(park.id))) {
      return
    }
    onBallparkIdsChange([...selectedParkIds, park.id])
    if (park.city && !cityList.includes(park.city)) {
      onCitiesChange([...cityList, park.city])
    }
  }

  function removePark(parkId) {
    if (!onBallparkIdsChange) {
      return
    }
    const park = parks.find((row) => String(row.id) === String(parkId))
    const nextIds = selectedParkIds.filter((id) => String(id) !== String(parkId))
    onBallparkIdsChange(nextIds)
    if (!park?.city) {
      return
    }
    const stillThere = nextIds.some((id) => {
      const other = parks.find((row) => String(row.id) === String(id))
      return other?.city === park.city
    })
    if (!stillThere) {
      onCitiesChange(cityList.filter((city) => city !== park.city))
    }
  }

  return (
    <>
      <Field
        label="Home venues"
        hint="Several cities rotate. Opponent or neutral means no home city — even when this club is the home team."
      >
        <SelectInput
          value={selected}
          disabled={disabled}
          onChange={(event) => onPolicyChange(event.target.value)}
        >
          {POLICIES.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </SelectInput>
      </Field>
      {selected === 'own' && cityList.length ? (
        <div className="col-span-full flex flex-wrap gap-2">
          {cityList.map((city) => (
            <button
              key={city}
              type="button"
              className="border border-rule bg-paper-deep px-2 py-1 text-sm text-ink"
              onClick={() => removeCity(city)}
              disabled={disabled}
              title="Remove city"
            >
              {city} ×
            </button>
          ))}
        </div>
      ) : null}
      <TeamLocationFields
        country={country}
        city={selected === 'own' ? draftCity : ''}
        showCity={selected === 'own'}
        onCountryChange={onCountryChange}
        onCityChange={addCity}
        cityHint={
          cityList.length
            ? 'Add another home city. Home games rotate through this list.'
            : 'Search a home city. Add more than one to split home games.'
        }
        countryHint={
          selected === 'opponent'
            ? 'No home city. Home games are played at the opponent’s stadium.'
            : selected === 'neutral'
              ? 'No home city. Home games use a neutral site.'
              : null
        }
        disabled={disabled}
      />
      {selected === 'own' && onBallparkIdsChange ? (
        <div className="col-span-full">
          <Field
            label="Home ballparks"
            hint="Assign every stadium this club uses. Home games rotate through them, including a second city such as Austin with San Antonio."
          >
            <SearchableSelect
              value=""
              options={parkOptions}
              onChange={addPark}
              placeholder="Add a ballpark…"
              emptyMessage={parksQuery.loading ? 'Loading ballparks…' : 'No more ballparks'}
              disabled={disabled}
            />
            {selectedParks.length ? (
              <ul className="mt-3 space-y-1.5">
                {selectedParks.map((park) => (
                  <li
                    key={String(park.id)}
                    className="flex items-center justify-between gap-2 border border-rule bg-paper-deep px-3 py-2 text-sm text-ink"
                  >
                    <span className="min-w-0 truncate">
                      {park.name}
                      {park.city ? ` — ${park.city}` : ''}
                    </span>
                    <button
                      type="button"
                      className="shrink-0 text-xs font-semibold uppercase tracking-[0.14em] text-rose-300"
                      onClick={() => removePark(park.id)}
                      disabled={disabled}
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-sm text-ink-muted">No ballparks assigned yet.</p>
            )}
          </Field>
        </div>
      ) : null}
    </>
  )
}

export function citiesFromTeam(team) {
  if (Array.isArray(team?.home_cities) && team.home_cities.length) {
    return team.home_cities
  }
  if (!team?.city) {
    return []
  }
  return String(team.city)
    .split(' / ')
    .map((part) => part.trim())
    .filter(Boolean)
}
