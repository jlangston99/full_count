/*
 * FILE GUIDE — BasicInfoSection.jsx
 * What this is: Shared Basic Info panel for Create/Edit League.
 * What the user sees: Name, abbreviation, region, branding, DH, and on-field rules (SIM-247).
 */
import { Panel } from '../AppSection.jsx'
import {
  Field,
  FieldGrid,
  HelpCallout,
  HelpFieldGuide,
  HelpPanel,
  SelectInput,
  TextInput,
} from '../AuthoringKit.jsx'
import { LogoPathAutofillField } from '../LogoPathAutofillField.jsx'
import { RulePackFields } from '../RulePackFields.jsx'

export function BasicInfoSection({
  basic,
  onUpdate,
  mapRegionOptions = [],
  customRegionOptions = [],
  countryOptions = [],
  showPrestige = false,
  disabled = false,
}) {
  return (
    <div id="league-basic">
      <Panel
        title="Basic Info"
        subtitle="League identity and sim flags. Name, abbreviation, and region are required."
        action={
          <HelpPanel title="Field guide" summary="Everything here maps directly to the top-level league record.">
          <HelpFieldGuide
            fields={[
              { label: 'Name + abbreviation', required: true, description: 'Full display name and short code used in standings and UI.', example: 'Global Diamond League / GDL' },
              {
                label: 'Region',
                required: true,
                description:
                  'World-map region (Pacific, Europe, …, World) or a country for single-country leagues. Same catalog as GET /api/regions (kind: region | country).',
                example: 'Europe or Japan',
              },
              { label: 'Level', required: false, description: 'Tier label for display; does not auto-wire relegation.', example: '1' },
              { label: 'Logo + colors', required: false, description: 'Optional branding. Blank logo auto-resolves from name/abbreviation.', example: '#0f172a / #22d3ee' },
              {
                label: 'Rule pack',
                required: false,
                description:
                  'Innings, DH, ghost runner, and mercy. Presets fill the same fields. New leagues start from the world default when you have not edited them.',
                example: 'MLB 2024 or Amateur 7-inning mercy',
              },
              ...(showPrestige
                ? [{ label: 'Prestige', required: false, description: '1–10 display prestige for the league office.', example: '5' }]
                : []),
            ]}
          />
          {!showPrestige ? (
            <HelpCallout title="League type & prestige">
              New leagues are created as major <span className="text-ink">Club</span> leagues. Unused types (minor, winter, etc.) and
              promo/relegation tiers are not exposed yet. Prestige is not entered here — it will be derived from club prestige later
              (backend still applies a temporary default).
            </HelpCallout>
          ) : null}
          <HelpCallout title="DH vs pitcher hitting">
            With DH off, lineups include the pitcher and late pinch-hit rules still apply. Turning DH on is the universal override for
            the whole league (including clubs that would otherwise play NL-style).
          </HelpCallout>
        </HelpPanel>
        }
      >
        <FieldGrid>
          <Field label="League Name" hint="Required">
            <TextInput
              value={basic.name}
              onChange={(event) => onUpdate('name', event.target.value)}
              placeholder="Global Diamond League"
              disabled={disabled}
            />
          </Field>
          <Field label="Abbreviation" hint="Required">
            <TextInput
              value={basic.abbreviation}
              onChange={(event) => onUpdate('abbreviation', event.target.value)}
              placeholder="GDL"
              disabled={disabled}
            />
          </Field>
          <Field
            label="Region"
            hint="Required"
            tip="World-map region (Europe, Pacific, …), a custom region, or one country for a single-country league."
          >
            <SelectInput
              value={basic.region}
              onChange={(event) => onUpdate('region', event.target.value)}
              disabled={disabled}
            >
              <option value="">Select a region or country</option>
              <optgroup label="World regions">
                {mapRegionOptions.map((region) => (
                  <option key={`region-${region}`} value={region}>
                    {region}
                  </option>
                ))}
              </optgroup>
              {customRegionOptions.length ? (
                <optgroup label="Custom regions">
                  {customRegionOptions.map((region) => (
                    <option key={`custom-${region}`} value={region}>
                      {region}
                    </option>
                  ))}
                </optgroup>
              ) : null}
              {countryOptions.length ? (
                <optgroup label="Countries (single-country leagues)">
                  {countryOptions.map((country) => (
                    <option key={`country-${country}`} value={country}>
                      {country}
                    </option>
                  ))}
                </optgroup>
              ) : null}
            </SelectInput>
          </Field>
          <Field
            label="Level"
            hint="Optional"
            tip="Display-only tier label (for example 1). Does not create promotion or relegation links by itself."
          >
            <TextInput
              value={basic.level}
              onChange={(event) => onUpdate('level', event.target.value)}
              placeholder="1"
              disabled={disabled}
            />
          </Field>
          {showPrestige ? (
            <Field label="Prestige (1–10)">
              <TextInput
                type="number"
                min="1"
                max="10"
                value={basic.prestige ?? '5'}
                onChange={(event) => onUpdate('prestige', event.target.value)}
                disabled={disabled}
              />
            </Field>
          ) : null}
          <Field label="Logo Path">
            <LogoPathAutofillField
              folder="leagues"
              name={basic.name}
              nickOrAbbr={basic.abbreviation}
              logoPath={basic.logo_path}
              colorPrimary={basic.color_primary}
              colorSecondary={basic.color_secondary}
              onLogoPathChange={(value) => onUpdate('logo_path', value)}
              onColorPrimaryChange={(value) => onUpdate('color_primary', value)}
              onColorSecondaryChange={(value) => onUpdate('color_secondary', value)}
              placeholder="logos/leagues/global-diamond.png"
              disabled={disabled}
            />
          </Field>
          <Field label="Primary Color">
            <TextInput
              value={basic.color_primary}
              onChange={(event) => onUpdate('color_primary', event.target.value)}
              placeholder="#0f172a"
              disabled={disabled}
            />
          </Field>
          <Field label="Secondary Color">
            <TextInput
              value={basic.color_secondary}
              onChange={(event) => onUpdate('color_secondary', event.target.value)}
              placeholder="#22d3ee"
              disabled={disabled}
            />
          </Field>
        </FieldGrid>

        <div className="mt-3">
          <Panel
            title="Rule pack"
            subtitle="Innings, DH, ghost, mercy, roster caps, counts, pitching rules, and defense shape."
            followExpandAll={false}
            defaultExpanded={false}
          >
            <RulePackFields values={basic} onUpdate={onUpdate} disabled={disabled} />
          </Panel>
        </div>
      </Panel>
    </div>
  )
}
