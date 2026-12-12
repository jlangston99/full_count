/*
 * FILE GUIDE — StageConfigFields.jsx
 * What this is: Format-specific structured controls for TournamentStage.config.
 * What the user sees: Primary decisions up front + Advanced accordion (Create/Edit/clone).
 * API endpoints: None; parent builds config via buildStageConfig
 */
import { CollapsibleSection } from './CollapsibleSection.jsx'
import { ActionButton, Field, FieldGrid, SelectInput, TextInput } from './AuthoringKit.jsx'
import {
  BEST_OF_GAME_OPTIONS,
  configHintForFormat,
  entryPathOptionsForFormat,
  GAMES_PER_PAIR_OPTIONS,
  HOME_ADVANTAGE_OPTIONS,
  OPENING_SEED_OPTIONS,
  POOL_PLACEMENT_OPTIONS,
  RESEED_METRIC_OPTIONS,
  SEEDING_INITIAL_OPTIONS,
  SERIES_HOME_PATTERN_PRESETS,
  TEAMS_PER_BRACKET_OPTIONS,
} from '../lib/stageConfigForm.js'
import { formatBestOfSelectLabel } from '../lib/format.js'
import { TiebreakerCriteriaEditor } from './TiebreakerCriteriaEditor.jsx'

/** Keep an out-of-list stored value selectable so edits do not wipe custom data. */
function optionsWithCurrent(options, current) {
  const value = current == null || current === '' ? '' : String(current)
  if (!value || options.includes(value)) return options
  return [...options, value]
}

function homePatternSelectValue(raw) {
  const value = raw == null ? '' : String(raw)
  if (!value) return ''
  if (SERIES_HOME_PATTERN_PRESETS.some((row) => row.value === value)) return value
  return '__custom__'
}

const BRACKET_FORMATS = new Set(['single_elim', 'double_elim', 'triple_elim'])

const SEEDING_INITIAL_LABELS = {
  last_round: 'Legacy last-round pool bands',
  national_ranking: 'National ranking',
  club_power: 'Club power',
  league_standing: 'League standing',
  random: 'Random',
  interweave: 'Legacy cross-pool interweave',
  pool_rank: 'Pool finish',
  split_bracket: 'Split bracket (winners / middle / losers)',
  preserve_entry_seeds: 'Preserve entry seeds',
}

const SEEDING_INITIAL_TIPS = {
  last_round:
    'Legacy behavior: order pool-finish bands, then assign unique bracket seeds. Existing stages retain this behavior; labels show pool and place.',
  national_ranking: 'Rank every team by national Elo, then use the standard 1-vs-N bracket tree.',
  club_power: 'Rank every club by its club-power rating, then use the standard 1-vs-N bracket tree.',
  league_standing: 'Rank every team by league standings, then use the standard 1-vs-N bracket tree.',
  random: 'Shuffle the field for a random draw. The result is not a true-rank bracket.',
  interweave:
    'Legacy pool-finish source. New stages use Pool finish with a placement option; stored stages continue to load.',
  pool_rank: 'Keep each team’s pool finish and display group-place labels such as A1 and B3.',
  split_bracket: 'Route finish bands into separate winners, middle, and losers bracket seed ranges.',
  preserve_entry_seeds: 'Keep the seed each team already has from the previous stage.',
}

const POOL_PLACEMENT_LABELS = {
  SAME_POOL: 'Same pool',
  POOL_PARTNER: 'Pool partners',
  POOL_AVOID: 'Avoid pools',
}

const POOL_PLACEMENT_TIPS = {
  SAME_POOL:
    'Place each pool in its own bracket region. Pair A1 vs An, A2 vs A(n−1), and give top pool finishers byes so the remaining first-round field is a power of two.',
  POOL_PARTNER:
    'Pair pools in twos: A1 vs Bn and B1 vs An, then C1 vs Dn and D1 vs Cn. Supports power-of-two pool counts.',
  POOL_AVOID:
    'Use higher-seed bracket positions to delay same-pool matchups, following the 4- and 8-pool top-four layouts. Supports power-of-two pool counts.',
}

const RESEED_METRIC_TIPS = {
  entry_seed: 'Use each team’s original bracket seed.',
  national_ranking: 'Reorder remaining teams by national Elo.',
  club_power: 'Reorder remaining clubs by club-power rating.',
  league_standing: 'Reorder remaining teams by league record.',
  pool_finish: 'Reorder remaining teams by their recorded pool finish.',
  random: 'Shuffle remaining teams before each round.',
}

const RESEED_METRIC_LABELS = {
  entry_seed: 'Entry seed',
  national_ranking: 'National ranking',
  club_power: 'Club power',
  league_standing: 'League standing',
  pool_finish: 'Pool finish',
  random: 'Random',
}

const OPENING_SEED_LABELS = {
  striped: 'Striped (default stripe layout)',
  contiguous: 'Contiguous',
  world_cup_pots: 'World Cup pots',
}

const HOME_ADVANTAGE_LABELS = {
  higher_seed: 'Higher seed',
  division_winner: 'Division winner',
  better_record_after_round1: 'Better record after round 1',
}

const SECTION_CLASS = 'space-y-3 rounded-xl border border-rule bg-paper-raised/60 p-3'
const SECTION_TITLE = 'text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint'
const HINT_CLASS = 'text-[11px] leading-5 text-ink-muted'
const PRIMARY_STRIP_CLASS = 'space-y-3 rounded-xl border border-rule bg-paper-raised p-3'

/**
 * Checkbox row used across stage config sections.
 */
function CheckboxField({ checked, onChange, label, hint }) {
  return (
    <label className="flex items-start gap-3 text-sm text-ink">
      <input
        type="checkbox"
        className="mt-0.5 h-4 w-4 rounded border-rule bg-paper-deep"
        checked={Boolean(checked)}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        <span className="font-medium text-ink">{label}</span>
        {hint ? <span className={`block ${HINT_CLASS}`}>{hint}</span> : null}
      </span>
    </label>
  )
}

/**
 * Collapsed-by-default Advanced block (does not follow page expand-all).
 */
function AdvancedAccordion({ subtitle, children }) {
  return (
    <CollapsibleSection
      title="Advanced"
      subtitle={subtitle}
      headingLevel="h4"
      defaultExpanded={false}
      followExpandAll={false}
      className="rounded-xl border border-rule bg-paper-deep/40 p-3"
      headerClassName="mb-0"
      bodyClassName="mt-3 space-y-3 border-t border-rule pt-3"
      collapsedLabel="Show ▾"
      expandedLabel="Hide ▴"
    >
      {children}
    </CollapsibleSection>
  )
}

/**
 * Seeding detail controls (advanced for brackets).
 */
function SeedingDetails({ fields, onChange }) {
  const initial = fields.seeding_initial || 'pool_rank'
  const poolPlacement = fields.seeding_pool_placement || 'POOL_PARTNER'
  return (
    <div className={SECTION_CLASS}>
      <p className={SECTION_TITLE}>Seeding details</p>
      <FieldGrid>
        <Field
          label="Initial seeding"
          hint="How teams get seeds when entering this bracket"
          tip={SEEDING_INITIAL_TIPS[initial] || 'Choose how the bracket field is seeded.'}
        >
          <SelectInput
            value={initial}
            onChange={(event) => onChange('seeding_initial', event.target.value)}
          >
            {optionsWithCurrent(SEEDING_INITIAL_OPTIONS, initial).map((value) => (
              <option key={value} value={value}>
                {SEEDING_INITIAL_LABELS[value] || value}
              </option>
            ))}
          </SelectInput>
        </Field>
        {initial === 'pool_rank' || initial === 'interweave' ? (
          <Field
            label="Pool placement"
            hint="How pool finishes are placed in the bracket"
            tip={POOL_PLACEMENT_TIPS[poolPlacement]}
          >
            <SelectInput
              value={poolPlacement}
              onChange={(event) => onChange('seeding_pool_placement', event.target.value)}
            >
              {POOL_PLACEMENT_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {POOL_PLACEMENT_LABELS[value]}
                </option>
              ))}
            </SelectInput>
          </Field>
        ) : null}
        <Field
          label="Re-seed metric"
          hint="Ordering criterion when re-pairing between rounds"
          tip={RESEED_METRIC_TIPS[fields.seeding_reseed_metric || 'entry_seed']}
        >
          <SelectInput
            value={fields.seeding_reseed_metric || 'entry_seed'}
            onChange={(event) => onChange('seeding_reseed_metric', event.target.value)}
          >
            {RESEED_METRIC_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {RESEED_METRIC_LABELS[value] || value}
              </option>
            ))}
          </SelectInput>
        </Field>
      </FieldGrid>
      <CheckboxField
        checked={fields.seeding_shuffle_within_band !== false}
        onChange={(value) => onChange('seeding_shuffle_within_band', value)}
        label="Shuffle within band"
        hint="Shuffle teams that share the same pool-finish band before assigning seeds"
      />
      <CheckboxField
        checked={Boolean(fields.seeding_order_band_by_stage_record)}
        onChange={(value) => onChange('seeding_order_band_by_stage_record', value)}
        label="Order band by stage record"
        hint="Within a finish band, order by record in the prior stage"
      />
    </div>
  )
}

/**
 * Who starts where: opening layout, play-in/split, independent brackets.
 */
function WhoStartsWhereSection({ format, fields, onChange }) {
  const rows = fields.entry_by_finish_rows || []
  const pathOptions = entryPathOptionsForFormat(format)
  const isTripleElim = format === 'triple_elim'
  const showNoGrandFinals = format === 'double_elim'

  function updateRow(index, key, value) {
    const next = rows.map((row, rowIndex) => (rowIndex === index ? { ...row, [key]: value } : row))
    onChange('entry_by_finish_rows', next)
  }

  function addRow() {
    onChange('entry_by_finish_rows', [...rows, { rank: '', path: 'winners' }])
  }

  function removeRow(index) {
    onChange(
      'entry_by_finish_rows',
      rows.filter((_, rowIndex) => rowIndex !== index),
    )
  }

  return (
    <div className={SECTION_CLASS}>
      <p className={SECTION_TITLE}>Who starts where</p>
      <p className={HINT_CLASS}>
        Opening layout, play-in / byes, split entry paths, and independent mini-brackets — placement before games tip.
      </p>
      <Field
        label="Opening seed allocation"
        hint="How global seeds map into independent mini-brackets (World Cup pots, contiguous, …)"
      >
        <SelectInput
          value={fields.opening_seed_allocation || ''}
          onChange={(event) => onChange('opening_seed_allocation', event.target.value)}
        >
          <option value="">Engine default (striped)</option>
          {OPENING_SEED_OPTIONS.map((value) => (
            <option key={value} value={value}>
              {OPENING_SEED_LABELS[value] || value}
            </option>
          ))}
        </SelectInput>
      </Field>
      <div className={`grid gap-4 ${isTripleElim ? 'md:grid-cols-4' : 'md:grid-cols-3'}`}>
        <Field label="Play-in byes" hint="Top seeds that bye the play-in round">
          <TextInput
            type="number"
            min="0"
            value={fields.play_in_byes ?? ''}
            onChange={(event) => onChange('play_in_byes', event.target.value)}
            placeholder="e.g. 4"
          />
        </Field>
        <Field label="Winners seeds" hint="Seed band for winners-bracket entrants">
          <TextInput
            type="number"
            min="1"
            value={fields.winners_seeds ?? ''}
            onChange={(event) => onChange('winners_seeds', event.target.value)}
            placeholder="e.g. 8"
          />
        </Field>
        {isTripleElim ? (
          <Field label="Middle seeds" hint="Seed band for middle bracket (L1) entrants">
            <TextInput
              type="number"
              min="1"
              value={fields.middle_seeds ?? ''}
              onChange={(event) => onChange('middle_seeds', event.target.value)}
              placeholder="e.g. 4"
            />
          </Field>
        ) : null}
        <Field label="Pairing" hint="Special first-round pairing mode">
          <SelectInput
            value={fields.pairing || ''}
            onChange={(event) => onChange('pairing', event.target.value)}
          >
            <option value="">Standard</option>
            <option value="cross_group_play_in">Cross-group play-in</option>
          </SelectInput>
        </Field>
      </div>
      <FieldGrid>
        <Field
          label="Independent bracket count"
          hint="Leave blank for one tree. Example: 16 = sixteen mini-brackets"
        >
          <TextInput
            type="number"
            min="1"
            value={fields.independent_bracket_count ?? ''}
            onChange={(event) => onChange('independent_bracket_count', event.target.value)}
            placeholder="e.g. 16"
          />
        </Field>
        <Field label="Teams per bracket" hint="Power of two (2, 4, 8, …)">
          <SelectInput
            value={fields.teams_per_bracket != null && fields.teams_per_bracket !== '' ? String(fields.teams_per_bracket) : ''}
            onChange={(event) => onChange('teams_per_bracket', event.target.value)}
          >
            <option value="">Not set</option>
            {optionsWithCurrent(TEAMS_PER_BRACKET_OPTIONS, fields.teams_per_bracket).map((value) => (
              <option key={value} value={value}>
                {value} teams
              </option>
            ))}
          </SelectInput>
        </Field>
      </FieldGrid>
      {showNoGrandFinals ? (
        <CheckboxField
          checked={Boolean(fields.no_grand_finals)}
          onChange={(value) => onChange('no_grand_finals', value)}
          label="No grand finals"
          hint="Advance winners-bracket and losers-bracket champions from each mini-bracket (sets no_grand_finals / advance_wb_and_lb)."
        />
      ) : null}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className={SECTION_TITLE}>Entry by finish</p>
          <ActionButton type="button" onClick={addRow}>
            Add finish rule
          </ActionButton>
        </div>
        <p className={HINT_CLASS}>
          {isTripleElim
            ? 'Map pool finish rank → winners (W), middle (L1), or losers (L2) path.'
            : 'Map pool finish rank → winners or losers bracket path (split-entry stages).'}
        </p>
        {rows.length ? (
          rows.map((row, index) => (
            <div
              key={`entry-finish-${index}`}
              className="grid gap-3 rounded-xl border border-rule bg-paper p-3 md:grid-cols-[1fr_1fr_auto]"
            >
              <Field label="Pool finish">
                <TextInput
                  type="number"
                  min="1"
                  value={row.rank}
                  onChange={(event) => updateRow(index, 'rank', event.target.value)}
                  placeholder="1"
                />
              </Field>
              <Field label="Path">
                <SelectInput
                  value={row.path || 'winners'}
                  onChange={(event) => updateRow(index, 'path', event.target.value)}
                >
                  {pathOptions.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <div className="flex items-end">
                <ActionButton type="button" tone="danger" onClick={() => removeRow(index)}>
                  Remove
                </ActionButton>
              </div>
            </div>
          ))
        ) : (
          <p className={`text-xs ${HINT_CLASS}`}>No finish → path rules.</p>
        )}
      </div>
    </div>
  )
}

/**
 * Home / series / advance controls.
 */
function HomeSeriesSection({ format, fields, onChange }) {
  return (
    <div className={SECTION_CLASS}>
      <p className={SECTION_TITLE}>Home / series</p>
      <FieldGrid>
        <Field label="Home advantage" hint="Who gets home for series games">
          <SelectInput
            value={fields.home_advantage || ''}
            onChange={(event) => onChange('home_advantage', event.target.value)}
          >
            <option value="">Engine default (higher seed)</option>
            {HOME_ADVANTAGE_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {HOME_ADVANTAGE_LABELS[value] || value}
              </option>
            ))}
          </SelectInput>
        </Field>
        <Field label="Series home pattern" hint="Preset H/A layout, or custom string matching series length">
          <SelectInput
            value={homePatternSelectValue(fields.series_home_pattern)}
            onChange={(event) => {
              const next = event.target.value
              if (next === '__custom__') {
                onChange('series_home_pattern', fields.series_home_pattern || 'H')
                return
              }
              onChange('series_home_pattern', next)
            }}
          >
            {SERIES_HOME_PATTERN_PRESETS.map((row) => (
              <option key={row.value || 'default'} value={row.value}>
                {row.label}
              </option>
            ))}
          </SelectInput>
        </Field>
        {homePatternSelectValue(fields.series_home_pattern) === '__custom__' ? (
          <Field label="Custom home pattern" hint="Letters H and A only (e.g. HHAAHAH)">
            <TextInput
              value={fields.series_home_pattern ?? ''}
              onChange={(event) => onChange('series_home_pattern', event.target.value)}
              placeholder="e.g. HHAAHAH"
            />
          </Field>
        ) : null}
        {format === 'double_elim' ? (
          <Field label="Grand final games" hint="Best-of length for grand finals (blank = default games)">
            <SelectInput
              value={fields.grand_final_games != null && fields.grand_final_games !== '' ? String(fields.grand_final_games) : ''}
              onChange={(event) => onChange('grand_final_games', event.target.value)}
            >
              <option value="">Use default games</option>
              {optionsWithCurrent(BEST_OF_GAME_OPTIONS, fields.grand_final_games).map((value) => (
                <option key={value} value={value}>
                  {formatBestOfSelectLabel(value)}
                </option>
              ))}
            </SelectInput>
          </Field>
        ) : null}
        <Field
          label="Advance after round"
          hint="Stop after this bracket round and advance winners (play-in stages)"
        >
          <TextInput
            type="number"
            min="1"
            value={fields.advance_after_round ?? ''}
            onChange={(event) => onChange('advance_after_round', event.target.value)}
            placeholder="e.g. 1"
          />
        </Field>
      </FieldGrid>
      <Field
        label="Divisional matchups"
        hint="Each higher seed picks from remaining bottom-half opponents. If none match the preference, they get the lowest remaining seed."
      >
        <SelectInput
          value={fields.divisional_matchups || 'off'}
          onChange={(event) => onChange('divisional_matchups', event.target.value)}
        >
          <option value="off">Off</option>
          <option value="avoid">Avoid divisional matchups</option>
          <option value="encourage">Encourage divisional matchups</option>
        </SelectInput>
      </Field>
    </div>
  )
}

/**
 * Per-round best-of overrides.
 */
function RoundBestOfSection({ fields, onAddRoundBestOf, onUpdateRoundBestOf, onRemoveRoundBestOf }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className={SECTION_TITLE}>Per-round best-of</p>
        <ActionButton type="button" onClick={onAddRoundBestOf}>
          Add round
        </ActionButton>
      </div>
      {(fields.round_best_of || []).length ? (
        (fields.round_best_of || []).map((row, index) => (
          <div
            key={`round-best-${index}`}
            className="grid gap-3 rounded-xl border border-rule bg-paper p-3 md:grid-cols-[1fr_1fr_auto]"
          >
            <Field label="Round">
              <TextInput
                type="number"
                min="1"
                value={row.round}
                onChange={(event) => onUpdateRoundBestOf(index, 'round', event.target.value)}
                placeholder="1"
              />
            </Field>
            <Field label="Games">
              <SelectInput
                value={row.games != null && row.games !== '' ? String(row.games) : ''}
                onChange={(event) => onUpdateRoundBestOf(index, 'games', event.target.value)}
              >
                <option value="">Select</option>
                {optionsWithCurrent(BEST_OF_GAME_OPTIONS, row.games).map((value) => (
                  <option key={value} value={value}>
                    {formatBestOfSelectLabel(value)}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <div className="flex items-end">
              <ActionButton type="button" tone="danger" onClick={() => onRemoveRoundBestOf(index)}>
                Remove
              </ActionButton>
            </div>
          </div>
        ))
      ) : (
        <p className={`text-xs ${HINT_CLASS}`}>No per-round overrides — every round uses default games.</p>
      )}
    </div>
  )
}

/**
 * Shared advanced knobs for pool / swiss formats.
 */
function GroupStageAdvanced({ fields, onChange }) {
  return (
    <AdvancedAccordion subtitle="Group redraw + tiebreakers">
      <CheckboxField
        checked={!fields.keep_groups}
        onChange={(value) => onChange('keep_groups', !value)}
        label="Random groups redrawn yearly?"
        hint="On = redraw membership each playing; off = sticky group names/membership when kept."
      />
      <TiebreakerCriteriaEditor
        value={fields.tiebreakers}
        onChange={(next) => onChange('tiebreakers', next)}
      />
    </AdvancedAccordion>
  )
}

/**
 * React component: Stage Config Fields.
 */
function StageConfigFields({ format, fields, onChange, onAddRoundBestOf, onUpdateRoundBestOf, onRemoveRoundBestOf }) {
  const hint = configHintForFormat(format)

  if (format === 'pool_play') {
    return (
      <div className="space-y-3">
        <div className={PRIMARY_STRIP_CLASS}>
          <p className={SECTION_TITLE}>Pool play</p>
          <p className={HINT_CLASS}>
            Full round-robin inside each named group (add groups below). Everyone plays every poolmate —
            schedule depth is games per opponent only (engine does not support a partial pool schedule yet).
          </p>
          <Field
            label="Games per poolmate"
            hint="1 = once; 2 = home-and-home. Multiplies the full round-robin."
          >
            <SelectInput
              value={String(fields.games_per_pair ?? '1')}
              onChange={(event) => onChange('games_per_pair', event.target.value)}
            >
              {optionsWithCurrent(GAMES_PER_PAIR_OPTIONS, fields.games_per_pair ?? '1').map((value) => (
                <option key={value} value={value}>
                  {value === '1' ? '1 — once' : value === '2' ? '2 — home-and-home' : `${value} games`}
                </option>
              ))}
            </SelectInput>
          </Field>
        </div>
        <GroupStageAdvanced fields={fields} onChange={onChange} />
      </div>
    )
  }

  if (format === 'swiss_pool_race') {
    const wins = Number.parseInt(String(fields.wins_to_advance ?? '4'), 10)
    const losses = Number.parseInt(String(fields.losses_to_eliminate ?? '4'), 10)
    const warnDeepRace =
      Number.isFinite(wins) &&
      Number.isFinite(losses) &&
      wins === losses &&
      wins >= 6
    return (
      <div className="space-y-3">
        <div className={PRIMARY_STRIP_CLASS}>
          <p className={SECTION_TITLE}>Swiss race</p>
          <p className={HINT_CLASS}>{hint}</p>
          <FieldGrid>
            <Field label="Wins to advance" hint="Default 4 (World Cup Stage 1)">
              <TextInput
                type="number"
                min="1"
                value={fields.wins_to_advance ?? '4'}
                onChange={(event) => onChange('wins_to_advance', event.target.value)}
              />
            </Field>
            <Field label="Losses to eliminate" hint="Default 4 (World Cup Stage 1)">
              <TextInput
                type="number"
                min="1"
                value={fields.losses_to_eliminate ?? '4'}
                onChange={(event) => onChange('losses_to_eliminate', event.target.value)}
              />
            </Field>
          </FieldGrid>
          {warnDeepRace ? (
            <p className="text-[11px] leading-5 text-amber-400/90">
              Deep races (W=L of 6+) on large fields may need cross-record floats; exact half is not guaranteed.
            </p>
          ) : null}
          <p className={HINT_CLASS}>Name the race groups in Groups below (required).</p>
        </div>
        <GroupStageAdvanced fields={fields} onChange={onChange} />
      </div>
    )
  }

  if (format === 'swiss') {
    return (
      <div className="space-y-3">
        <div className={PRIMARY_STRIP_CLASS}>
          <p className={SECTION_TITLE}>Swiss (fixed rounds)</p>
          <p className={HINT_CLASS}>
            Secondary variant: fixed round count with same-record pairing. Prefer Swiss race when you want
            wins-to-advance / losses-to-eliminate thresholds.
          </p>
          <Field label="Rounds" hint="One game per pairing each round">
            <TextInput
              type="number"
              min="1"
              value={fields.swiss_rounds ?? '5'}
              onChange={(event) => onChange('swiss_rounds', event.target.value)}
            />
          </Field>
          <p className={HINT_CLASS}>Name groups below (required).</p>
        </div>
        <GroupStageAdvanced fields={fields} onChange={onChange} />
      </div>
    )
  }

  if (BRACKET_FORMATS.has(format)) {
    const elimLabel =
      format === 'double_elim' ? 'Double elimination' : format === 'triple_elim' ? 'Triple elimination' : 'Single elimination'
    return (
      <div className="space-y-3">
        <div className={PRIMARY_STRIP_CLASS}>
          <p className={SECTION_TITLE}>Bracket · {elimLabel}</p>
          <p className={HINT_CLASS}>
            Elim depth is the Format above. Here: field size, series length, and whether survivors re-pair or stay on fixed paths.
          </p>
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Team count" hint="Optional bracket size hint">
              <TextInput
                type="number"
                min="2"
                value={fields.team_count ?? ''}
                onChange={(event) => onChange('team_count', event.target.value)}
                placeholder="e.g. 8"
              />
            </Field>
            <Field
              label="Seeded bracket"
              hint="Yes = place by seed; No = random placement (separate from re-pair each round)"
            >
              <SelectInput
                value={fields.seeded === false ? 'false' : 'true'}
                onChange={(event) => onChange('seeded', event.target.value === 'true')}
              >
                <option value="true">Yes</option>
                <option value="false">No</option>
              </SelectInput>
            </Field>
            <Field label="Series length" hint="7 = first to 4 wins (league playoff default); 1 = single game">
              <SelectInput
                value={String(fields.default_games ?? '7')}
                onChange={(event) => onChange('default_games', event.target.value)}
              >
                {optionsWithCurrent(BEST_OF_GAME_OPTIONS, fields.default_games ?? '7').map((value) => (
                  <option key={value} value={value}>
                    {formatBestOfSelectLabel(value)}
                  </option>
                ))}
              </SelectInput>
            </Field>
          </div>
          <Field
            label="Bracket pairing mode"
            hint="Fixed paths keep slot geometry; NCAA-style locked halves when reseed is off land in SIM-464 (engine)."
          >
            <SelectInput
              value={fields.seeding_reseed_each_round === false ? 'locked' : 'reseed'}
              onChange={(event) => onChange('seeding_reseed_each_round', event.target.value === 'reseed')}
            >
              <option value="reseed">Re-pair by seed each round</option>
              <option value="locked">Fixed bracket paths (locked tree)</option>
            </SelectInput>
          </Field>
        </div>
        <AdvancedAccordion subtitle="Seeding details, who starts where, home/series, per-round best-of">
          <SeedingDetails fields={fields} onChange={onChange} />
          <WhoStartsWhereSection format={format} fields={fields} onChange={onChange} />
          <HomeSeriesSection format={format} fields={fields} onChange={onChange} />
          <RoundBestOfSection
            fields={fields}
            onAddRoundBestOf={onAddRoundBestOf}
            onUpdateRoundBestOf={onUpdateRoundBestOf}
            onRemoveRoundBestOf={onRemoveRoundBestOf}
          />
        </AdvancedAccordion>
      </div>
    )
  }

  if (format === 'best_of_series') {
    return (
      <div className="space-y-3">
        <div className={PRIMARY_STRIP_CLASS}>
          <p className={SECTION_TITLE}>Best-of series</p>
          <p className={HINT_CLASS}>{hint}</p>
          <Field label="Series games" hint="Odd series length (or 1); paren shows first-to wins">
            <SelectInput
              value={String(fields.series_games ?? '7')}
              onChange={(event) => onChange('series_games', event.target.value)}
            >
              {optionsWithCurrent(BEST_OF_GAME_OPTIONS, fields.series_games ?? '7').map((value) => (
                <option key={value} value={value}>
                  {formatBestOfSelectLabel(value)}
                </option>
              ))}
            </SelectInput>
          </Field>
        </div>
      </div>
    )
  }

  return <p className={HINT_CLASS}>{hint}</p>
}

export default StageConfigFields
