/*
 * FILE GUIDE — TeamsSection.jsx
 * What this is: Shared Teams panel for Create/Edit League.
 * What the user sees: Card rows on Edit League; a compact club grid on Create League.
 */
import { Fragment, useMemo, useState } from 'react'

import { Panel } from '../AppSection.jsx'
import {
  ActionButton,
  Field,
  FieldGrid,
  HelpCallout,
  HelpFieldGuide,
  HelpPanel,
  SelectInput,
  TextInput,
} from '../AuthoringKit.jsx'
import { TeamLocationFields } from '../TeamLocationFields.jsx'
import { LogoPathAutofillField } from '../LogoPathAutofillField.jsx'
import { useJson } from '../../lib/api.js'
import { cleanText } from '../../lib/leagueAuthoring.js'
import { spreadsheetRowError } from '../../lib/leagueTeamsValidation.js'

const PLACEMENT_SEP = '\u001f'

function placementKey(subleague, division) {
  return `${subleague ?? ''}${PLACEMENT_SEP}${division ?? ''}`
}

function parsePlacementKey(value) {
  const index = String(value).indexOf(PLACEMENT_SEP)
  if (index < 0) return { subleague: '', division: value }
  return {
    subleague: value.slice(0, index),
    division: value.slice(index + PLACEMENT_SEP.length),
  }
}

function SpreadsheetTeams({
  teams,
  placementOptions,
  onAddTeam,
  onUpdateTeam,
  onRemoveTeam,
  onDuplicateTeam,
  onPlaceTeam,
  onFillClubs,
  divisionCount = 1,
  defaultCountry = '',
  showCountryColumn = false,
  disabled = false,
  lockNotice = null,
  requireTeams = true,
}) {
  const [fillCount, setFillCount] = useState(() => String(Math.max(divisionCount, 1)))
  const [fillCountEdited, setFillCountEdited] = useState(false)
  const nationsQuery = useJson('/api/nations', { enabled: showCountryColumn })

  const desiredFillCount = String(Math.max(divisionCount, 1))
  if (!fillCountEdited && fillCount !== desiredFillCount) {
    setFillCount(desiredFillCount)
  }

  const nationOptions = useMemo(() => {
    const rows = nationsQuery.data || []
    return rows
      .map((nation) => {
        const name = nation?.name
        if (!name) return null
        const abbr = nation.abbreviation || ''
        return {
          value: name,
          label: abbr ? `${name} (${abbr})` : name,
        }
      })
      .filter(Boolean)
      .sort((left, right) => left.value.localeCompare(right.value))
  }, [nationsQuery.data])

  const rowErrors = teams.map((team) => spreadsheetRowError(team, defaultCountry))
  const errorCount = rowErrors.filter(Boolean).length
  const columnCount = 6 + (showCountryColumn ? 1 : 0)

  function changeDivision(teamId, value) {
    const placement = parsePlacementKey(value)
    if (onPlaceTeam) {
      onPlaceTeam(teamId, placement.subleague, placement.division)
      return
    }
    onUpdateTeam(teamId, 'subleague', placement.subleague)
    onUpdateTeam(teamId, 'division', placement.division)
  }

  function handleFill() {
    const count = Number.parseInt(fillCount, 10)
    if (!Number.isFinite(count) || count < 1) return
    onFillClubs?.(count)
  }

  const subtitle = errorCount
    ? `${errorCount} started ${errorCount === 1 ? 'row needs' : 'rows need'} name, nickname, abbreviation, or country.`
    : requireTeams
      ? 'Required — at least one complete club. Blank rows are omitted. Country follows the league region when that region is a country.'
      : 'Existing club roster. Reassign divisions here; new complete rows can be added during offseason.'

  return (
    <div id="league-teams">
      <Panel
        title="Teams"
        subtitle={subtitle}
        action={
          disabled ? null : (
            <div className="flex flex-wrap items-center justify-end gap-2">
              <label className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                Fill clubs
                <input
                  type="number"
                  min={1}
                  step={1}
                  inputMode="numeric"
                  aria-label="Number of clubs to fill"
                  value={fillCount}
                  onChange={(event) => {
                    setFillCountEdited(true)
                    setFillCount(event.target.value)
                  }}
                  className="w-20 border border-rule bg-paper-raised px-2 py-1.5 text-sm font-medium normal-case tracking-normal text-ink outline-none focus:border-link focus:ring-1 focus:ring-link/30"
                />
              </label>
              <ActionButton type="button" onClick={handleFill}>
                Fill clubs
              </ActionButton>
              <ActionButton type="button" onClick={onAddTeam}>
                Add row
              </ActionButton>
            </div>
          )
        }
      >
        {lockNotice}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[48rem] border-collapse text-left text-sm">
            <thead className="bg-paper-deep">
              <tr>
                {['Name', 'Nick', 'Abbr', 'City', 'Division', ...(showCountryColumn ? ['Country'] : [])].map(
                  (label) => (
                    <th
                      key={label}
                      className="px-2 py-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint"
                    >
                      {label}
                    </th>
                  ),
                )}
                <th className="px-2 py-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                  <span className="sr-only">Row actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {teams.map((team, teamIndex) => {
                const error = rowErrors[teamIndex]
                const missing = {
                  name: Boolean(error) && !cleanText(team.name),
                  nick: Boolean(error) && !cleanText(team.nick_name),
                  abbr: Boolean(error) && !cleanText(team.abbreviation),
                  country: Boolean(error) && !cleanText(team.country) && !cleanText(defaultCountry),
                }
                const knownPlacement = placementOptions.some(
                  (option) =>
                    option.subleague === team.subleague && (option.divisions || []).includes(team.division),
                )
                const defaultPlacement = {
                  subleague: placementOptions[0]?.subleague ?? '',
                  division: placementOptions[0]?.divisions?.[0] ?? '',
                }
                const usingDefaultPlacement = !cleanText(team.subleague) && !cleanText(team.division)
                const selectValue =
                  knownPlacement || !usingDefaultPlacement
                    ? placementKey(team.subleague, team.division)
                    : placementKey(defaultPlacement.subleague, defaultPlacement.division)
                const errorId = error ? `team-row-error-${team.id}` : undefined
                const describedBy = errorId

                return (
                  <Fragment key={team.id}>
                    <tr className="border-t border-rule align-top">
                      <td className="px-2 py-2">
                        <TextInput
                          aria-label={`Team ${teamIndex + 1} name`}
                          aria-invalid={missing.name || undefined}
                          aria-describedby={describedBy}
                          value={team.name}
                          onChange={(event) => onUpdateTeam(team.id, 'name', event.target.value)}
                          placeholder="Mexico City"
                          disabled={disabled}
                          autoComplete="off"
                          className={missing.name ? 'border-danger' : ''}
                        />
                      </td>
                      <td className="px-2 py-2">
                        <TextInput
                          aria-label={`Team ${teamIndex + 1} nickname`}
                          aria-invalid={missing.nick || undefined}
                          aria-describedby={describedBy}
                          value={team.nick_name}
                          onChange={(event) => onUpdateTeam(team.id, 'nick_name', event.target.value)}
                          placeholder="Aztecs"
                          disabled={disabled}
                          autoComplete="off"
                          className={missing.nick ? 'border-danger' : ''}
                        />
                      </td>
                      <td className="w-24 px-2 py-2">
                        <TextInput
                          aria-label={`Team ${teamIndex + 1} abbreviation`}
                          aria-invalid={missing.abbr || undefined}
                          aria-describedby={describedBy}
                          value={team.abbreviation}
                          onChange={(event) => onUpdateTeam(team.id, 'abbreviation', event.target.value)}
                          placeholder="MEX"
                          disabled={disabled}
                          autoComplete="off"
                          className={missing.abbr ? 'border-danger' : ''}
                        />
                      </td>
                      <td className="px-2 py-2">
                        <TextInput
                          aria-label={`Team ${teamIndex + 1} city`}
                          value={team.city}
                          onChange={(event) => onUpdateTeam(team.id, 'city', event.target.value)}
                          placeholder="City"
                          disabled={disabled}
                          autoComplete="off"
                        />
                      </td>
                      <td className="min-w-36 px-2 py-2">
                        <SelectInput
                          aria-label={`Team ${teamIndex + 1} division`}
                          value={selectValue}
                          onChange={(event) => changeDivision(team.id, event.target.value)}
                          disabled={disabled}
                        >
                          {!knownPlacement && !usingDefaultPlacement ? (
                            <option value={placementKey(team.subleague, team.division)}>
                              {team.division || '—'}
                            </option>
                          ) : null}
                          {placementOptions.map((option) => (
                            <optgroup key={option.subleague || 'unnamed-sub'} label={option.subleague || '—'}>
                              {(option.divisions || []).map((division) => (
                                <option
                                  key={placementKey(option.subleague, division)}
                                  value={placementKey(option.subleague, division)}
                                >
                                  {division || '—'}
                                </option>
                              ))}
                            </optgroup>
                          ))}
                        </SelectInput>
                      </td>
                      {showCountryColumn ? (
                        <td className="min-w-40 px-2 py-2">
                          <SelectInput
                            aria-label={`Team ${teamIndex + 1} country`}
                            aria-invalid={missing.country || undefined}
                            aria-describedby={describedBy}
                            value={team.country}
                            onChange={(event) => onUpdateTeam(team.id, 'country', event.target.value)}
                            disabled={disabled}
                            className={missing.country ? 'border-danger' : ''}
                          >
                            <option value="">{nationsQuery.loading ? 'Loading countries…' : 'Country'}</option>
                            {team.country && !nationOptions.some((option) => option.value === team.country) ? (
                              <option value={team.country}>{team.country}</option>
                            ) : null}
                            {nationOptions.map((option) => (
                              <option key={option.value} value={option.value}>
                                {option.label}
                              </option>
                            ))}
                          </SelectInput>
                        </td>
                      ) : null}
                      <td className="px-2 py-2">
                        {!disabled ? (
                          <div className="flex items-start gap-2">
                            <ActionButton
                              type="button"
                              className="px-2 py-1.5"
                              onClick={() => onDuplicateTeam?.(team.id)}
                            >
                              Duplicate
                            </ActionButton>
                            <ActionButton
                              type="button"
                              tone="danger"
                              className="px-2 py-1.5"
                              onClick={() => onRemoveTeam(team.id)}
                              disabled={teams.length === 1}
                            >
                              Remove
                            </ActionButton>
                          </div>
                        ) : null}
                      </td>
                    </tr>
                    {error ? (
                      <tr className="border-t border-rule">
                        <td colSpan={columnCount} className="px-2 pb-2">
                          <p id={errorId} role="alert" data-testid="team-row-error" className="text-xs text-danger">
                            {error}
                          </p>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}

export function TeamsSection({
  teams,
  placementOptions,
  onAddTeam,
  onUpdateTeam,
  onRemoveTeam,
  onDuplicateTeam,
  onPlaceTeam,
  onFillClubs,
  divisionCount = 1,
  defaultCountry = '',
  showCountryColumn = false,
  disabled = false,
  lockNotice = null,
  requireTeams = true,
  presentation = 'cards',
}) {
  if (presentation === 'spreadsheet') {
    return (
      <SpreadsheetTeams
        teams={teams}
        placementOptions={placementOptions}
        onAddTeam={onAddTeam}
        onUpdateTeam={onUpdateTeam}
        onRemoveTeam={onRemoveTeam}
        onDuplicateTeam={onDuplicateTeam}
        onPlaceTeam={onPlaceTeam}
        onFillClubs={onFillClubs}
        divisionCount={divisionCount}
        defaultCountry={defaultCountry}
        showCountryColumn={showCountryColumn}
        disabled={disabled}
        lockNotice={lockNotice}
        requireTeams={requireTeams}
      />
    )
  }

  return (
    <div id="league-teams">
      <Panel
        title="Teams"
        subtitle={
          requireTeams
            ? 'Required — at least one complete team row. Blank rows are omitted from the payload.'
            : 'Existing club roster for this league. Reassign divisions here; new complete rows can be added during offseason.'
        }
        action={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <HelpPanel title="Team row requirements" summary="Name, nickname, abbreviation, and country are required once you start a row.">
          <HelpFieldGuide
            fields={[
              { label: 'Name + nickname + abbreviation', required: true, description: 'City/ club name, mascot, and 2–4 letter code.', example: 'Mexico City / Aztecs / MEX' },
              { label: 'Country', required: true, description: 'Nationality label for display and international features.', example: 'Mexico' },
              {
                label: 'Subleague + division',
                required: true,
                description:
                  'Must match Structure section names (blank structure uses the league abbreviation). Changing subleague resets division to the first division in that subleague.',
                example: 'GDL / East',
              },
              { label: 'Logo + colors', required: false, description: 'Optional per-team branding overrides.', example: 'logos/teams/mex.png' },
            ]}
          />
          <HelpCallout title="Partial rows fail validation">
            Typing in any field activates a row. Either complete all four required fields or clear the row before saving.
          </HelpCallout>
            </HelpPanel>
            {disabled ? null : (
              <ActionButton type="button" onClick={onAddTeam}>
                Add team row
              </ActionButton>
            )}
          </div>
        }
      >
        {lockNotice}
        <div className="space-y-3">
          {teams.map((team, teamIndex) => {
            const divisionChoices =
              placementOptions.find((option) => option.subleague === team.subleague)?.divisions ||
              placementOptions[0]?.divisions ||
              []

            return (
              <div key={team.id} className="border border-rule bg-paper-deep p-4">
                <div className="flex items-center justify-between gap-3 border-b border-rule pb-4">
                  <div>
                    <p className="text-sm font-semibold text-ink">Team {teamIndex + 1}</p>
                    <p className="text-xs text-ink-faint">Use the structure selections to assign the club to the right division.</p>
                  </div>
                  {!disabled ? (
                    <ActionButton type="button" tone="danger" onClick={() => onRemoveTeam(team.id)} disabled={teams.length === 1}>
                      Remove
                    </ActionButton>
                  ) : null}
                </div>

                <FieldGrid className="mt-3">
                  <Field label="Team Name">
                    <TextInput
                      value={team.name}
                      onChange={(event) => onUpdateTeam(team.id, 'name', event.target.value)}
                      placeholder="Mexico City"
                      disabled={disabled}
                    />
                  </Field>
                  <Field label="Nickname">
                    <TextInput
                      value={team.nick_name}
                      onChange={(event) => onUpdateTeam(team.id, 'nick_name', event.target.value)}
                      placeholder="Aztecs"
                      disabled={disabled}
                    />
                  </Field>
                  <Field label="Abbreviation">
                    <TextInput
                      value={team.abbreviation}
                      onChange={(event) => onUpdateTeam(team.id, 'abbreviation', event.target.value)}
                      placeholder="MEX"
                      disabled={disabled}
                    />
                  </Field>
                  <TeamLocationFields
                    country={team.country}
                    city={team.city}
                    onCountryChange={(value) => onUpdateTeam(team.id, 'country', value)}
                    onCityChange={(value) => onUpdateTeam(team.id, 'city', value)}
                    disabled={disabled}
                  />
                  <Field label="Subleague">
                    <SelectInput
                      value={team.subleague}
                      onChange={(event) => onUpdateTeam(team.id, 'subleague', event.target.value)}
                      disabled={disabled}
                    >
                      {placementOptions.map((option) => (
                        <option key={option.subleague || 'unnamed-sub'} value={option.subleague}>
                          {option.subleague || '—'}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field label="Division">
                    <SelectInput
                      value={team.division}
                      onChange={(event) => onUpdateTeam(team.id, 'division', event.target.value)}
                      disabled={disabled}
                    >
                      {divisionChoices.map((division) => (
                        <option key={`${team.id}-${division || 'unnamed-div'}`} value={division}>
                          {division || '—'}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field label="Logo Path">
                    <LogoPathAutofillField
                      folder="teams"
                      name={team.name}
                      nickOrAbbr={team.nick_name}
                      logoPath={team.logo_path}
                      colorPrimary={team.color_primary}
                      colorSecondary={team.color_secondary}
                      onLogoPathChange={(value) => onUpdateTeam(team.id, 'logo_path', value)}
                      onColorPrimaryChange={(value) => onUpdateTeam(team.id, 'color_primary', value)}
                      onColorSecondaryChange={(value) => onUpdateTeam(team.id, 'color_secondary', value)}
                      placeholder="logos/teams/mexico-city-aztecs.png"
                      disabled={disabled}
                    />
                  </Field>
                  <Field label="Primary Color">
                    <TextInput
                      value={team.color_primary}
                      onChange={(event) => onUpdateTeam(team.id, 'color_primary', event.target.value)}
                      placeholder="#0f172a"
                      disabled={disabled}
                    />
                  </Field>
                  <Field label="Secondary Color">
                    <TextInput
                      value={team.color_secondary}
                      onChange={(event) => onUpdateTeam(team.id, 'color_secondary', event.target.value)}
                      placeholder="#f59e0b"
                      disabled={disabled}
                    />
                  </Field>
                </FieldGrid>
              </div>
            )
          })}
        </div>
      </Panel>
    </div>
  )
}
