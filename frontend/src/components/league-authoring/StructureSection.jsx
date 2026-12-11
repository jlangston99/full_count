/*
 * FILE GUIDE — StructureSection.jsx
 * What this is: Shared Structure panel for Create/Edit League.
 * What the user sees: Subleague/division builder with add/remove controls.
 */
import { Panel } from '../AppSection.jsx'
import {
  ActionButton,
  Field,
  HelpCallout,
  HelpList,
  HelpPanel,
  HelpText,
  TextInput,
} from '../AuthoringKit.jsx'
import { cleanText } from '../../lib/leagueAuthoring.js'

export function StructureSection({
  subleagues,
  leagueAbbreviation,
  onAddSubleague,
  onUpdateSubleagueName,
  onRemoveSubleague,
  onAddDivision,
  onUpdateDivisionName,
  onRemoveDivision,
  disabled = false,
  lockNotice = null,
}) {
  const singleSubleague = subleagues.length === 1
  const abbrHint = cleanText(leagueAbbreviation) || 'league abbreviation'

  return (
    <div id="league-structure">
      <Panel
        title="Structure"
        subtitle="Subleagues contain divisions. Team placement dropdowns mirror whatever you define here."
        action={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <HelpPanel title="How structure works" summary="At least one subleague with one division. Names are optional when there is only one of each.">
          <HelpText>
            A simple single-table league can leave names blank — they use the{' '}
            <span className="text-white">league abbreviation</span> when saved (never &quot;Main&quot;). Split
            divisions when standings should be grouped (East/West) or when schedule logic needs opponent classes across subleagues.
          </HelpText>
          <HelpList
            items={[
              'Subleague = top grouping (e.g. American League, National League, or leave blank for a single-table league).',
              'Division = standings bucket inside a subleague. Teams pick both when you add roster rows.',
              'With one subleague or one division, names are optional. Once you add a second, every name in that level is required.',
              'You cannot remove the last subleague or last division in a subleague.',
            ]}
          />
          <HelpCallout title="Common mistake">
            Adding teams before defining divisions places them in the first subleague/division. Set structure first for multi-division leagues.
          </HelpCallout>
            </HelpPanel>
            {disabled ? null : (
              <ActionButton type="button" onClick={onAddSubleague}>
                Add subleague
              </ActionButton>
            )}
          </div>
        }
      >
        {lockNotice}
        <div className="space-y-3">
          {subleagues.map((subleague, subleagueIndex) => {
            const singleDivision = subleague.divisions.length === 1
            return (
              <div key={subleague.id} className="rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4">
                <div className="flex flex-col gap-3 border-b border-slate-800/70 pb-4 lg:flex-row lg:items-end">
                  <Field
                    label={`Subleague ${subleagueIndex + 1}`}
                    hint={singleSubleague ? `Optional — blank uses ${abbrHint}` : 'Required'}
                    className="flex-1"
                  >
                    <TextInput
                      value={subleague.name}
                      onChange={(event) => onUpdateSubleagueName(subleague.id, event.target.value)}
                      placeholder={singleSubleague ? abbrHint : 'American League'}
                      disabled={disabled}
                    />
                  </Field>
                  {!disabled ? (
                    <div className="flex gap-2">
                      <ActionButton type="button" onClick={() => onAddDivision(subleague.id)}>
                        Add division
                      </ActionButton>
                      <ActionButton
                        type="button"
                        tone="danger"
                        onClick={() => onRemoveSubleague(subleague.id)}
                        disabled={subleagues.length === 1}
                      >
                        Remove
                      </ActionButton>
                    </div>
                  ) : null}
                </div>

                <div className="mt-4 grid gap-3 xl:grid-cols-2">
                  {subleague.divisions.map((division, divisionIndex) => (
                    <div key={division.id} className="rounded-2xl border border-slate-800/80 bg-slate-900/70 p-4">
                      <Field
                        label={`Division ${divisionIndex + 1}`}
                        hint={singleDivision ? `Optional — blank uses ${abbrHint}` : 'Required'}
                      >
                        <TextInput
                          value={division.name}
                          onChange={(event) => onUpdateDivisionName(subleague.id, division.id, event.target.value)}
                          placeholder={singleDivision ? abbrHint : 'East'}
                          disabled={disabled}
                        />
                      </Field>
                      {!disabled ? (
                        <div className="mt-3 flex justify-end">
                          <ActionButton
                            type="button"
                            tone="danger"
                            onClick={() => onRemoveDivision(subleague.id, division.id)}
                            disabled={subleague.divisions.length === 1}
                          >
                            Remove
                          </ActionButton>
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </Panel>
    </div>
  )
}
