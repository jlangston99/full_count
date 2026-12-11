/*
 * FILE GUIDE — ScheduleSection.jsx
 * What this is: Shared Schedule panel for Create/Edit League.
 * What the user sees: Schedule mode and game-count fields.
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
import {
  OPPONENT_CLASS_COUNT_DEFAULTS,
  scheduleTypeOptions,
} from '../../lib/leagueAuthoring.js'

export function ScheduleSection({
  schedule,
  onUpdate,
  disabled = false,
  lockNotice = null,
  highlightMissingOpponentCounts = false,
}) {
  const opponentClassActive = schedule.config_type === 'by_opponent_class'
  const missingOpponentCountClass = (field) =>
    highlightMissingOpponentCounts && opponentClassActive && schedule[field] === ''
      ? 'border-danger focus:border-danger focus:ring-danger/30'
      : ''
  return (
    <div id="league-schedule">
      <Panel
        title="Schedule"
        subtitle="Required — pick a mode; opponent-class can optionally add a season max."
        action={
        <HelpPanel title="Schedule modes explained" summary="total_games = one target per team; by_opponent_class = class counts, optional season max.">
          <HelpFieldGuide
            fields={[
              {
                label: 'Single total-games target',
                required: true,
                description: 'Each team plays this many games total. Simplest option — use for standard 162-game seasons.',
                example: '162',
              },
              {
                label: 'By opponent class',
                required: true,
                description:
                  'Set three counts: vs same division, vs same subleague (other divisions), vs other subleagues. Leave total blank for exact counts; set total as a season max (class counts become minimums, then ratio fill).',
                example: '10 / 5 / 0 with total 100 → ~16 / 7 / 0',
              },
            ]}
          />
          <HelpCallout tone="warning" title="Active fields depend on mode">
            In total-games mode, opponent-class fields are not sent. In opponent-class mode, class counts are required; total games is optional (blank = exact class counts).
          </HelpCallout>
        </HelpPanel>
        }
      >
        {lockNotice}
        <FieldGrid>
          <Field
            label="Schedule Mode"
            tip="Single total: each club plays one season-long game count (e.g. 162). Opponent class: set three counts by who they play; optionally add a season max."
          >
            <SelectInput
              value={schedule.config_type}
              onChange={(event) => onUpdate('config_type', event.target.value)}
              disabled={disabled}
            >
              {scheduleTypeOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </SelectInput>
          </Field>
          <Field
            label="Total Games"
            hint={opponentClassActive ? 'Optional max for opponent-class mode' : 'Required for total-games mode'}
            tip={
              opponentClassActive
                ? 'Leave blank for exact class counts. Set a number to use class counts as minimums and ratio-fill toward this season max (never above it).'
                : 'Used only in single-total mode.'
            }
          >
            <TextInput
              type="number"
              min="1"
              value={schedule.total_games}
              onChange={(event) => onUpdate('total_games', event.target.value)}
              placeholder={opponentClassActive ? 'optional max' : '162'}
              disabled={disabled}
            />
          </Field>
          <Field
            label="Games vs Division"
            hint={opponentClassActive && schedule.total_games ? 'Minimum when total is set' : 'Used for opponent-class mode'}
            tip="Opponent-class only: games against clubs in the same division. Leave blank in single-total mode."
          >
            <TextInput
              type="number"
              min="0"
              value={schedule.games_vs_division}
              onChange={(event) => onUpdate('games_vs_division', event.target.value)}
              placeholder={OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_division}
              disabled={disabled}
              className={missingOpponentCountClass('games_vs_division')}
            />
          </Field>
          <Field
            label="Games vs Same Subleague"
            hint={opponentClassActive && schedule.total_games ? 'Minimum when total is set' : 'Used for opponent-class mode'}
            tip="Opponent-class only: games against other divisions in the same subleague (not your own division)."
          >
            <TextInput
              type="number"
              min="0"
              value={schedule.games_vs_same_subleague}
              onChange={(event) => onUpdate('games_vs_same_subleague', event.target.value)}
              placeholder={OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_same_subleague}
              disabled={disabled}
              className={missingOpponentCountClass('games_vs_same_subleague')}
            />
          </Field>
          <Field
            label="Games vs Other Subleague"
            hint={opponentClassActive && schedule.total_games ? 'Minimum when total is set' : 'Used for opponent-class mode'}
            tip="Opponent-class only: games against clubs in a different subleague. With one subleague this is usually 0."
          >
            <TextInput
              type="number"
              min="0"
              value={schedule.games_vs_other_subleague}
              onChange={(event) => onUpdate('games_vs_other_subleague', event.target.value)}
              placeholder={OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_other_subleague}
              disabled={disabled}
              className={missingOpponentCountClass('games_vs_other_subleague')}
            />
          </Field>
        </FieldGrid>
      </Panel>
    </div>
  )
}
