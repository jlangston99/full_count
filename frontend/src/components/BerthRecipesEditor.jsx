/*
 * FILE GUIDE — BerthRecipesEditor.jsx
 * What this is: Author named berth recipes (champion, finalists, top N, playoff, league table).
 * What the user sees: One card per recipe, destination edition, and the rule shape.
 * API endpoints: None — parent sends berth_recipes on create/update.
 */
import { ActionButton, Field, FieldGrid, SelectInput, TextInput } from './AuthoringKit.jsx'
import {
  BERTH_EDITION_NEXT,
  BERTH_EDITION_THIS,
  BERTH_RECIPE_LEAGUE_PLAYOFF,
  BERTH_RECIPE_LEAGUE_TABLE,
  BERTH_RECIPE_TOP_N,
  PLAYOFF_MODE_DIVISION,
  PLAYOFF_MODE_TOP_N,
  berthRecipeKindOptions,
} from '../lib/tournamentAuthoring.js'

/**
 * React component: named berth recipe list.
 */
export default function BerthRecipesEditor({
  recipes = [],
  stages = [],
  seriesOptions = [],
  leagues = [],
  onChange,
  onAdd,
  onRemove,
}) {
  function update(index, field, value) {
    onChange(recipes.map((recipe, recipeIndex) => (
      recipeIndex === index ? { ...recipe, [field]: value } : recipe
    )))
  }

  return (
    <div className="space-y-4">
      {recipes.length ? recipes.map((recipe, index) => {
        const isPlayoff = recipe.kind === BERTH_RECIPE_LEAGUE_PLAYOFF
        const isTable = recipe.kind === BERTH_RECIPE_LEAGUE_TABLE
        const needsCount = recipe.kind === BERTH_RECIPE_TOP_N || isTable || (isPlayoff && recipe.playoff_mode !== PLAYOFF_MODE_DIVISION)
        const needsLeague = isPlayoff || isTable
        return (
          <div key={recipe.id || index} className="rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4">
            <div className="mb-3 flex items-center justify-between gap-3">
              <p className="text-sm font-semibold text-white">Berth recipe {index + 1}</p>
              <ActionButton type="button" tone="danger" onClick={() => onRemove(index)}>
                Remove
              </ActionButton>
            </div>
            <FieldGrid>
              <Field
                label="Recipe"
                hint="Copied to the next edition as a rule, not as clubs"
                tip="Stage champion: the winner of a chosen stage. Finalists: winner and runner-up. Top N from stage: the best N places. League playoff berths: a playoff-shaped field from a league. League table berths: top N from the table when there are no playoffs. The rule clones forward — not the clubs themselves."
              >
                <SelectInput value={recipe.kind} onChange={(event) => update(index, 'kind', event.target.value)}>
                  {berthRecipeKindOptions.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </SelectInput>
              </Field>
              <Field
                label="Destination tournament"
                tip="Which tournament series receives the berth (often GAC). This event’s result fills a slot there."
              >
                <SelectInput
                  value={recipe.target_series_key}
                  onChange={(event) => update(index, 'target_series_key', event.target.value)}
                >
                  {seriesOptions.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </SelectInput>
              </Field>
              <Field
                label="Edition"
                tip="This edition fills the destination happening the same year. Next edition covers the destination until this event plays again (multi-year cadence)."
              >
                <SelectInput value={recipe.edition || BERTH_EDITION_THIS} onChange={(event) => update(index, 'edition', event.target.value)}>
                  <option value={BERTH_EDITION_THIS}>This edition</option>
                  <option value={BERTH_EDITION_NEXT}>Next edition</option>
                </SelectInput>
              </Field>
              {isPlayoff ? (
                <Field
                  label="Playoff shape"
                  tip="Top N: take the best N from the league table into the destination. Division winners + wild cards: each champ plus leftover wildcards — same idea as league playoff invites."
                >
                  <SelectInput
                    value={recipe.playoff_mode || PLAYOFF_MODE_TOP_N}
                    onChange={(event) => update(index, 'playoff_mode', event.target.value)}
                  >
                    <option value={PLAYOFF_MODE_TOP_N}>Top N from the league table</option>
                    <option value={PLAYOFF_MODE_DIVISION}>Division winners + wild cards</option>
                  </SelectInput>
                </Field>
              ) : isTable ? (
                <Field
                  label="Source league"
                  hint="Regular-season table, no playoff required"
                  tip="League whose regular-season standings feed this berth. Use for no-playoffs table bids into GAC."
                >
                  <SelectInput
                    value={recipe.source_league_id || ''}
                    onChange={(event) => update(index, 'source_league_id', event.target.value)}
                  >
                    <option value="">Select league</option>
                    {leagues.map((league) => (
                      <option key={league.id} value={String(league.id)}>
                        {league.abbreviation || league.name}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
              ) : (
                <Field
                  label="Source stage"
                  tip="Which stage of this tournament supplies the finishers (e.g. Final Four for top_n_stage or group stage for group winners)."
                >
                  <SelectInput
                    value={recipe.source_stage_number || '1'}
                    onChange={(event) => update(index, 'source_stage_number', event.target.value)}
                  >
                    {(stages.length ? stages : [{ stage_number: 1, name: 'Stage 1' }]).map((stage, stageIndex) => {
                      const number = stage.stage_number || stageIndex + 1
                      return (
                        <option key={number} value={String(number)}>
                          {number}. {stage.name || `Stage ${number}`}
                        </option>
                      )
                    })}
                  </SelectInput>
                </Field>
              )}
              {needsLeague && isPlayoff ? (
                <Field
                  label="Source league"
                  tip="League whose playoff/table the recipe reads. Blank uses this tournament’s linked league when it has one."
                >
                  <SelectInput
                    value={recipe.source_league_id || ''}
                    onChange={(event) => update(index, 'source_league_id', event.target.value)}
                  >
                    <option value="">This tournament's league</option>
                    {leagues.map((league) => (
                      <option key={league.id} value={String(league.id)}>
                        {league.abbreviation || league.name}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
              ) : null}
              {needsCount ? (
                <Field
                  label="Spots"
                  hint={isPlayoff || isTable ? 'Top N clubs from the league table' : 'How many finishers from that stage'}
                  tip={
                    isPlayoff || isTable
                      ? 'How many clubs from that league table earn a destination berth (1 = table champion).'
                      : 'How many finishers from the source stage are placed into the destination.'
                  }
                >
                  <TextInput
                    value={isPlayoff ? recipe.top_n : recipe.spots}
                    onChange={(event) => update(index, isPlayoff ? 'top_n' : 'spots', event.target.value)}
                  />
                </Field>
              ) : null}
              {isPlayoff && recipe.playoff_mode === PLAYOFF_MODE_DIVISION ? (
                <Field
                  label="Wild cards"
                  hint="Best remaining clubs after each division winner"
                  tip="Extra clubs after each division winner. Combined with winners, these form the playoff-shaped berth field into the destination."
                >
                  <TextInput
                    value={recipe.wildcard_spots}
                    onChange={(event) => update(index, 'wildcard_spots', event.target.value)}
                  />
                </Field>
              ) : null}
              <Field label="Notes" className="col-span-full">
                <TextInput value={recipe.notes} onChange={(event) => update(index, 'notes', event.target.value)} />
              </Field>
            </FieldGrid>
          </div>
        )
      }) : (
        <div className="rounded-2xl border border-dashed border-slate-700/80 bg-slate-950/30 p-4 text-sm text-slate-400">
          No berth recipes yet. Add one to send a stage champion, finalists, top N, league playoff field, or a league table (no playoffs) somewhere else.
        </div>
      )}
      <ActionButton type="button" onClick={onAdd}>
        Add berth recipe
      </ActionButton>
    </div>
  )
}
