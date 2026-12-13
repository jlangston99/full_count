/*
 * FILE GUIDE — PlayoffsSection.jsx
 * What this is: Shared Playoffs panel for Create/Edit League.
 * What the user sees: Enable playoffs, GAC table berth (works with playoffs off), advance mode, series length, field size.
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
  ToggleField,
} from '../AuthoringKit.jsx'
import {
  divisionStandingsBasisOptions,
  leaguePlayoffUsesSubleaguePods,
  optionalInteger,
  playoffModeOptions,
  playoffSeedingOrderOptions,
  seriesLengthOptions,
  splitWildcardSpots,
  suggestedWildcardSpots,
  topNOptions,
} from '../../lib/leagueAuthoring.js'
import { TiebreakerCriteriaEditor } from '../TiebreakerCriteriaEditor.jsx'

export function PlayoffsSection({
  playoffs,
  divisionTotal,
  subleagueTotal = 1,
  playoffFieldSize,
  onUpdate,
  onEnable,
  disabled = false,
  lockNotice = null,
}) {
  const wildcards = optionalInteger(playoffs.wildcard_spots) ?? 0
  const wildcardSplits =
    playoffs.mode === 'division_winners_wildcards' && subleagueTotal >= 2
      ? splitWildcardSpots(wildcards, subleagueTotal)
      : null
  const usesPods = leaguePlayoffUsesSubleaguePods(subleagueTotal, playoffFieldSize)
  const evenWildcards = !wildcardSplits || wildcardSplits.every((spots) => spots === wildcardSplits[0])
  const perSubleagueWildcard = wildcardSplits?.[0] ?? 0
  return (
    <div id="league-playoffs">
      <Panel
        title="Playoffs"
        subtitle="Optional playoffs create a Postseason I tournament. A GAC bid can use the league table even when playoffs are off."
        action={
        <HelpPanel title="Who advances + format" summary="Matches seed playoff configs: entry rules from standings, then a single-elim bracket.">
          <HelpFieldGuide
            fields={[
              {
                label: 'Top N from league',
                required: false,
                description: 'Best for one-table leagues. Takes the top 2, 4, or 8 clubs by overall standings.',
                example: 'Top 4',
              },
              {
                label: 'Division winners + wildcards',
                required: false,
                description:
                  'Each division sends its winner; remaining spots are wildcards. Division winners can use overall or division-game records. With 2+ subleagues, wildcards split evenly per subleague. Field size must be 2, 4, or 8.',
                example: '2 subleagues × (2 winners + 1 wildcard) → 6 is invalid; use 2 wildcards → 4 or 4 wildcards → 8',
              },
              {
                label: 'Series length',
                required: false,
                description: 'Series length per bracket round (same as seeded league playoffs — default first to 4 wins).',
                example: 'Best of 7 (first to 4 wins)',
              },
              {
                label: 'Divisional matchups',
                required: false,
                description:
                  'Avoid prefers a cross-division opponent from the remaining bottom-half seeds; encourage prefers a same-division opponent. If every remaining option is (or is not) a divisional matchup, that seed gets the lowest remaining seed.',
                example: '3 teams from one division, #1 from that division → 1v4 and 2v3',
              },
              {
                label: 'Seeding order',
                required: false,
                description:
                  'Winners-first keeps division champs above wildcards. League standing re-ranks all invitees by overall record so a strong wildcard can seed above a weak division winner.',
                example: '95-win wildcard as seed 1 over an 82-win division champ',
              },
            ]}
          />
          <HelpCallout title="How this is stored">
            Enabling playoffs adds a recurring yearly <span className="text-ink">postseason_i</span>{' '}
            tournament with <span className="text-ink">entry_config</span> rules and a{' '}
            <span className="text-ink">single_elim</span> stage — the same shape as Create Tournament and seeded league playoffs.
          </HelpCallout>
        </HelpPanel>
        }
      >
        {lockNotice}
        <div className="space-y-3">
          <ToggleField
            label="Add league playoffs"
            hint="Creates a recurring playoff for this league."
            tip="Turns on a yearly Postseason I tournament seeded from these standings rules. Save creates that tournament with the league."
            checked={playoffs.enabled}
            onChange={onEnable}
            disabled={disabled}
          />

          <ToggleField
            label="GAC berth from league table"
            hint="Sends top finishers into the Global Americas Championship."
            tip="Use when this league has no playoffs but still awards a berth into the GAC from the regular-season table."
            checked={Boolean(playoffs.gac_berth_enabled)}
            onChange={(checked) => onUpdate('gac_berth_enabled', checked)}
            disabled={disabled}
          />

          {playoffs.gac_berth_enabled ? (
            <Field
              label="GAC table spots"
              hint="1 = champion; 2+ = top N"
              tip="How many clubs from the full league table earn a Global Americas Championship berth. 1 is the table champion."
            >
              <TextInput
                type="number"
                min="1"
                value={playoffs.gac_berth_spots}
                onChange={(event) => onUpdate('gac_berth_spots', event.target.value)}
                disabled={disabled}
              />
            </Field>
          ) : null}

          {playoffs.enabled ? (
            <FieldGrid>
              <Field
                label="Who advances"
                tip="Top N: best clubs by overall table. Division winners + wildcards: each division champ plus leftover wildcards. Field size must end up 2, 4, or 8."
              >
                <SelectInput
                  value={playoffs.mode}
                  onChange={(event) => onUpdate('mode', event.target.value)}
                  disabled={disabled}
                >
                  {playoffModeOptions.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field
                label="Series length"
                hint="Games per bracket round"
                tip="Best-of length for every bracket round (e.g. Best of 7 = first to 4 wins). Same length for the whole playoff."
              >
                <SelectInput
                  value={playoffs.series_length}
                  onChange={(event) => onUpdate('series_length', event.target.value)}
                  disabled={disabled}
                >
                  {seriesLengthOptions.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </SelectInput>
              </Field>

              {playoffs.mode === 'top_n' ? (
                <Field
                  label="Field size"
                  hint="Top N overall"
                  tip="How many clubs from the full league table enter the bracket. Must be 2, 4, or 8."
                >
                  <SelectInput
                    value={playoffs.top_n}
                    onChange={(event) => onUpdate('top_n', event.target.value)}
                    disabled={disabled}
                  >
                    {topNOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
              ) : (
                <>
                  <Field
                    label="Division winner basis"
                    hint="Wildcards and overall seeding continue to use overall records."
                    tip="Choose whether division champions are decided by all regular-season games or only games between clubs in the same division. Ties still use the league's tiebreaker rules."
                  >
                    <SelectInput
                      value={playoffs.division_standings_basis || 'overall'}
                      onChange={(event) =>
                        onUpdate('division_standings_basis', event.target.value)
                      }
                      disabled={disabled}
                    >
                      {divisionStandingsBasisOptions.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field
                    label="Wildcard spots"
                    hint={
                      subleagueTotal >= 2
                        ? `Division winners: ${divisionTotal}. Prefer a count divisible by ${subleagueTotal} so each subleague gets the same number.`
                        : `Division winners: ${divisionTotal}. Total field = winners + wildcards (must be 2, 4, or 8).`
                    }
                    tip="Extra invitees after each division winner. Winners + wildcards must total 2, 4, or 8. With 2+ subleagues, wildcards split evenly per subleague."
                  >
                    <TextInput
                      type="number"
                      min="0"
                      value={playoffs.wildcard_spots}
                      onChange={(event) => onUpdate('wildcard_spots', event.target.value)}
                      placeholder={String(suggestedWildcardSpots(divisionTotal))}
                      disabled={disabled}
                    />
                  </Field>
                </>
              )}

              <Field
                label="Seeding order"
                hint="How seeds are numbered"
                tip="Separate from divisional matchups. Winners-first: division or subleague winners seed above wildcards. League standing: everyone is re-ranked by record, so a wildcard can seed above a winner."
              >
                <SelectInput
                  value={playoffs.seeding_order || 'winners_first'}
                  onChange={(event) => onUpdate('seeding_order', event.target.value)}
                  disabled={disabled}
                >
                  {playoffSeedingOrderOptions.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </SelectInput>
              </Field>

              <Field
                label="Divisional matchups"
                hint="First-round pairing preference"
                tip="Off: ordinary seed pairing. Avoid: higher seeds pick remaining lower seeds from other divisions when possible. Encourage: higher seeds pick remaining lower seeds from the same division when possible. If none match, they get the lowest remaining seed."
              >
                <SelectInput
                  value={playoffs.divisional_matchups || 'off'}
                  onChange={(event) => onUpdate('divisional_matchups', event.target.value)}
                  disabled={disabled}
                >
                  <option value="off">Off</option>
                  <option value="avoid">Avoid divisional matchups</option>
                  <option value="encourage">Encourage divisional matchups</option>
                </SelectInput>
              </Field>

              <div className="col-span-full space-y-2 border border-rule bg-paper-deep px-4 py-3 text-sm text-ink-muted">
                <div>
                  Bracket field size: <span className="font-semibold text-ink">{playoffFieldSize || '—'}</span>
                  {playoffs.mode === 'division_winners_wildcards' ? (
                    <span className="text-ink-faint">
                      {' '}
                      ({divisionTotal} division winner{divisionTotal === 1 ? '' : 's'} +{' '}
                      {wildcards} wildcard{wildcards === 1 ? '' : 's'})
                    </span>
                  ) : null}
                </div>
                {wildcardSplits && wildcards > 0 ? (
                  <div className="text-ink-muted">
                    Wildcards:{' '}
                    <span className="font-semibold text-ink">
                      {evenWildcards
                        ? `${perSubleagueWildcard} per subleague`
                        : wildcardSplits.map((spots) => spots).join(' / ')}
                    </span>
                    {evenWildcards ? null : (
                      <span className="text-warning">
                        {' '}
                        (must be divisible by {subleagueTotal} — each subleague needs the same count)
                      </span>
                    )}
                  </div>
                ) : null}
                {playoffs.mode === 'division_winners_wildcards' && usesPods ? (
                  <div className="text-ink-muted">
                    Bracket: each subleague plays its own pod until{' '}
                    <span className="font-semibold text-ink">
                      Final {subleagueTotal}
                    </span>
                    ; early rounds prefer same-division matchups when encourage is on (default for
                    multi-subleague leagues).
                  </div>
                ) : null}
                {playoffs.mode === 'division_winners_wildcards' && subleagueTotal === 3 ? (
                  <div className="text-ink-muted">
                    Bracket: wildcards still split per subleague, but the field mixes across
                    subleagues (no pods). Division matchups are encouraged by default.
                  </div>
                ) : null}
              </div>

              <div className="col-span-full">
                <TiebreakerCriteriaEditor
                  value={playoffs.tiebreakers}
                  onChange={(next) => onUpdate('tiebreakers', next)}
                  disabled={disabled}
                />
              </div>
            </FieldGrid>
          ) : null}
        </div>
      </Panel>
    </div>
  )
}
