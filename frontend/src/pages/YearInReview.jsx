/*
 * FILE GUIDE — YearInReview.jsx
 * What this is: Broadsheet year-in-review article for one completed world season.
 * What the user sees: Champions, awards, milestones, records, and standout players.
 * API endpoints: GET /api/review/season/:year
 */
import { Link, useParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import EntityLink from '../components/EntityLink.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'
import { formatRecord } from '../lib/format.js'

function ChampionList({ title, items, emptyText }) {
  if (!items?.length) {
    return (
      <div>
        <h3 className="font-display text-lg font-bold text-ink">{title}</h3>
        <p className="mt-2 text-sm text-ink-muted">{emptyText}</p>
      </div>
    )
  }
  return (
    <div>
      <h3 className="font-display text-lg font-bold text-ink">{title}</h3>
      <ul className="mt-3 divide-y divide-rule border-y border-rule">
        {items.map((item) => {
          const key = `${item.kind}-${item.league_id || item.tournament_id || item.team_id}`
          const season = item.source?.season
          return (
            <li key={key} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                  {item.league_name || item.tournament_name || 'Champion'}
                </p>
                <div className="mt-1 flex items-center gap-2">
                  {item.team_id ? (
                    <TeamMark
                      team={{
                        id: item.team_id,
                        abbreviation: item.team_abbreviation,
                        name: item.team_name,
                      }}
                      size="xs"
                    />
                  ) : null}
                  {item.team_id ? (
                    <EntityLink type="team" id={item.team_id} className="font-semibold text-ink">
                      {item.team_name || item.team_abbreviation || `Team ${item.team_id}`}
                    </EntityLink>
                  ) : (
                    <span className="font-semibold text-ink">{item.team_name || '—'}</span>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-sm text-ink-muted">
                {item.wins != null ? <span>{formatRecord(item.wins, item.losses)}</span> : null}
                {item.league_id && season ? (
                  <Link
                    to={`/almanac/league/${item.league_id}/${season}`}
                    className="text-link hover:text-link-hover"
                  >
                    Almanac
                  </Link>
                ) : null}
                {item.tournament_id ? (
                  <Link
                    to={`/almanac/tournament/${item.tournament_id}`}
                    className="text-link hover:text-link-hover"
                  >
                    Almanac
                  </Link>
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function FactList({ items, emptyText, labelKey = 'award_label', renderMeta }) {
  if (!items?.length) {
    return <p className="text-sm text-ink-muted">{emptyText}</p>
  }
  return (
    <ul className="divide-y divide-rule border-y border-rule">
      {items.map((item, index) => {
        const label =
          item[labelKey] ||
          item.milestone_label ||
          item.headline ||
          item.record_key ||
          item.reason ||
          'Fact'
        const rowKey = item.award_id || item.milestone_id || item.event_id || `${label}-${index}`
        return (
          <li key={rowKey} className="flex flex-wrap items-start justify-between gap-3 py-3">
            <div className="min-w-0">
              <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                {label}
              </p>
              <div className="mt-1">
                {item.player_id ? (
                  <EntityLink type="player" id={item.player_id} className="font-semibold text-ink">
                    {item.player_name || `Player ${item.player_id}`}
                  </EntityLink>
                ) : (
                  <span className="font-semibold text-ink">{item.player_name || '—'}</span>
                )}
              </div>
              {renderMeta ? <div className="mt-1 text-sm text-ink-muted">{renderMeta(item)}</div> : null}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

function YearInReview() {
  const { year } = useParams()
  const season = Number(year)
  const review = useJson(season ? `/api/review/season/${season}` : null, {
    enabled: Boolean(season),
    deps: [season],
  })

  if (review.loading && !review.data) {
    return <LoadingState label="Loading year in review..." />
  }

  if (review.error) {
    return <ErrorState error={review.error} onRetry={review.reload} />
  }

  const data = review.data || {}
  const sections = data.sections || {}
  const counts = data.counts || {}
  const champions = sections.champions || {}
  const awards = sections.awards || {}
  const milestones = sections.milestones || {}
  const records = sections.records || {}
  const standouts = sections.standouts || {}

  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Year in review"
        title={data.headline || `Year in Review: ${season}`}
        subtitle={data.lede || 'Template-driven season summary grounded in almanac facts.'}
        meta={[
          { label: 'Season', value: String(season), tone: 'accent' },
          {
            label: 'Champions',
            value: String((counts.league_champions || 0) + (counts.tournament_champions || 0)),
          },
          { label: 'Awards', value: String(counts.awards || 0) },
        ]}
        actions={
          <Link
            to={`/history?season=${season}`}
            className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
          >
            History archive
          </Link>
        }
      />

      <StatGrid
        items={[
          { label: 'League titles', value: counts.league_champions ?? 0, help: 'From league almanacs' },
          { label: 'Cup titles', value: counts.tournament_champions ?? 0, help: 'Completed tournaments' },
          { label: 'Awards', value: counts.awards ?? 0, help: 'Published honor roll' },
          { label: 'Milestones', value: counts.milestones ?? 0, help: 'Rare achievements' },
        ]}
      />

      <article className="space-y-8 border-y-2 border-ink py-6">
        <Panel title={champions.title || 'Champions'} subtitle={champions.lede}>
          <div className="grid gap-8 lg:grid-cols-2">
            <ChampionList
              title="League champions"
              items={champions.league_champions}
              emptyText="No league champions archived for this season."
            />
            <ChampionList
              title="Tournament champions"
              items={champions.tournament_champions}
              emptyText="No completed tournament champions for this season."
            />
          </div>
        </Panel>

        <Panel title={awards.title || 'Awards'} subtitle={awards.lede}>
          <FactList
            items={awards.items}
            emptyText="No awards published for this season."
            labelKey="award_label"
            renderMeta={(item) =>
              item.team ? (
                <span className="inline-flex items-center gap-2">
                  <TeamMark team={item.team} size="xs" />
                  <span>
                    {item.team.abbreviation ||
                      `${item.team.name || ''} ${item.team.nick_name || ''}`.trim()}
                  </span>
                </span>
              ) : null
            }
          />
        </Panel>

        <Panel title={milestones.title || 'Milestones'} subtitle={milestones.lede}>
          <FactList
            items={milestones.items}
            emptyText="No milestones recorded for this season."
            labelKey="milestone_label"
          />
        </Panel>

        <Panel title={records.title || 'Records'} subtitle={records.lede}>
          <FactList
            items={records.items}
            emptyText={
              typeof records.lede === 'string' && !(records.items || []).length
                ? records.lede
                : 'No record breaks for this season.'
            }
            labelKey="headline"
          />
        </Panel>

        <Panel title={standouts.title || 'Standout players'} subtitle={standouts.lede}>
          <FactList
            items={standouts.items}
            emptyText="No standout award winners to feature."
            labelKey="reason"
          />
        </Panel>
      </article>
    </div>
  )
}

export default YearInReview
