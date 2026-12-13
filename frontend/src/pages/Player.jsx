/*
 * FILE GUIDE — Player.jsx
 * What this is: Individual player profile and statistics (SIM-533 sectioned broadsheet).
 * What the user sees: Identity hero, bio, FA prefs with current contract and
 *   club offers (SIM-514/515), skills + timeline, stats + filters, honors.
 * API endpoints: GET /api/players/:id
 */
// --- Section: Imports ---
import { Link, useParams, useSearchParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { HelpTip } from '../components/AuthoringKit.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { NationalitiesMark } from '../components/NationMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import PlayerStatsFilters from '../components/PlayerStatsFilters.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { TransactionTeamLink } from '../components/TransactionEntityLinks.jsx'
import SkillsBar from '../components/SkillsBar.jsx'
import SkillsTimelineChart from '../components/SkillsTimelineChart.jsx'
import { useJson } from '../lib/api.js'
import {
  FA_WEIGHT_TIPS,
  describeCurrentContract,
  describeFaPreference,
  exactFaPreferenceLines,
  faWeightRows,
} from '../lib/faPreferenceCopy.js'
import {
  formatContractMoney,
  formatDecimal,
  formatSimWhen,
  getBrandPanelStyle,
  isPitcher,
  isTwoWayPlayer,
  resolveAssetUrl,
  statusLabel,
  teamName,
} from '../lib/format.js'
import {
  buildPlayerStatTable,
  careerYearBounds,
  ipToOuts,
  outsToIp,
  parsePlayerStatFilters,
  rowHasPlayingTime,
  selectionAfterToggle,
  writePlayerStatFilters,
} from '../lib/playerStatsTable.js'
import { parkAdjustedNumber } from '../lib/parkAdjustment.js'
import { fieldingStatsRecorded } from '../lib/statFilters.js'

const GROWTH_LABELS = { early: 'Early growth', steady: 'Steady growth', late: 'Late growth' }
const DECLINE_LABELS = { steady: 'Steady decline', mid: 'Mid decline', steep: 'Steep decline' }
const FA_SECTION_TIPS = {
  weights:
    'These percentages are ranking shares, not the player’s exact deal. Exact year, AAV, money, prestige, hometown, and Culture preferences are listed below.',
  hardNos:
    'Absolute vetoes. An offer that hits a hard no is rejected outright, no matter how strong the rest looks.',
  softNos:
    'Dislikes that lower offer appeal but do not auto-reject. Soft nos apply penalties when ranking deals.',
}

function countCell(row, key) {
  if (row?.statsHidden || row?.[key] == null || row?.[key] === '') {
    return '—'
  }
  return row[key]
}

function formatFaMoney(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return String(value)
  if (Math.abs(n) >= 1_000_000) {
    const millions = n / 1_000_000
    return `$${Number.isInteger(millions) ? millions : millions.toFixed(1)}M`
  }
  if (Math.abs(n) >= 1_000) return `$${Math.round(n / 1_000)}K`
  return `$${n}`
}

function faRange(label, minValue, maxValue, formatValue = (value) => String(value)) {
  if (minValue == null && maxValue == null) return null
  if (minValue != null && maxValue != null) return `${label} between ${formatValue(minValue)} and ${formatValue(maxValue)}`
  if (minValue != null) return `${label} of at least ${formatValue(minValue)}`
  return `${label} of at most ${formatValue(maxValue)}`
}

/** Readable hard/soft-no sentences for the player panel. */
function summarizeFaNos(nos, { hard = false } = {}) {
  if (!nos || typeof nos !== 'object') return []
  const verb = hard ? 'Will not sign' : 'Less interested'
  const parts = []
  if (nos.hometown_team) {
    parts.push(hard ? 'Will not sign with the hometown team.' : 'Less interested in the hometown team.')
  }
  if (nos.hometown_nation) {
    parts.push(
      hard
        ? 'Will not sign with a club in the hometown nation.'
        : 'Less interested in clubs in the hometown nation.',
    )
  }
  if (nos.home_region) {
    parts.push(
      hard
        ? 'Will not sign with a club in the home region.'
        : 'Less interested in clubs in the home region.',
    )
  }
  if (Array.isArray(nos.team_ids) && nos.team_ids.length) {
    parts.push(`${verb} with clubs ${nos.team_ids.join(', ')}.`)
  }
  if (Array.isArray(nos.nation_ids) && nos.nation_ids.length) {
    parts.push(`${verb} with clubs in nations ${nos.nation_ids.join(', ')}.`)
  }
  if (Array.isArray(nos.regions) && nos.regions.length) {
    parts.push(`${verb} with clubs in ${nos.regions.join(', ')}.`)
  }
  if (nos.min_prestige != null) {
    parts.push(
      hard
        ? `Will not sign with a league below prestige ${nos.min_prestige}.`
        : `Loses interest below league prestige ${nos.min_prestige}.`,
    )
  }
  const years = faRange('contract length', nos.min_years, nos.max_years, (value) => `${value} year${Number(value) === 1 ? '' : 's'}`)
  if (years) parts.push(hard ? `Will not sign unless the ${years}.` : `Interested in a ${years}.`)
  const aav = faRange('AAV', nos.min_aav, nos.max_aav, formatFaMoney)
  if (aav) parts.push(hard ? `Will not sign unless the ${aav}.` : `Cools when the ${aav} is missed.`)
  const total = faRange('total money', nos.min_total, nos.max_total, formatFaMoney)
  if (total) parts.push(hard ? `Will not sign unless the ${total}.` : `Cools when the ${total} is missed.`)
  return parts
}

function IdentityRow({ items }) {
  return (
    <div className="grid grid-cols-2 border-y border-rule sm:grid-cols-3 lg:grid-cols-6">
      {items.map((item) => (
        <div key={item.label} className="min-w-0 border-rule bg-paper-raised p-4">
          <p className="text-[11px] font-semibold uppercase leading-snug tracking-[0.18em] text-ink-faint break-words">
            {item.label}
          </p>
          {typeof item.value === 'string' || typeof item.value === 'number' ? (
            <p className="mt-2 font-display text-2xl font-bold leading-snug text-ink break-words">{item.value}</p>
          ) : (
            <div className="mt-2 min-w-0 break-words">{item.value}</div>
          )}
        </div>
      ))}
    </div>
  )
}

function percent(part, whole) {
  if (!whole) return '—'
  return `${((part / whole) * 100).toFixed(1)}%`
}

function careerSnapshot(rows, role) {
  const lines = rows || []
  const sum = (key) => lines.reduce((total, row) => total + (Number(row?.[key]) || 0), 0)
  const hits = sum('hits')
  const ab = sum('ab')
  const bb = sum('bb')
  const hbp = sum('hbp')
  const sf = sum('sf')
  const pa = sum('pa')
  const hr = sum('hr')
  const so = sum('so')
  const doubles = sum('doubles')
  const triples = sum('triples')
  const outs = lines.reduce((total, row) => total + ipToOuts(row?.ip), 0)
  const innings = outs / 3
  const er = sum('er')
  const hitsAllowed = sum('h')
  const walksAllowed = sum('bb_allowed')
  const strikeoutsPitched = sum('so_pitched')
  const wins = sum('w')
  const losses = sum('l')
  const battersFaced = outs + hitsAllowed + walksAllowed + sum('hbp')
  const singles = hits - doubles - triples - hr
  const slg = ab ? (singles + doubles * 2 + triples * 3 + hr * 4) / ab : null
  const obpDen = ab + bb + hbp + sf
  if (role === 'pitching') {
    return [
      { label: 'IP', value: outs ? String(outsToIp(outs)) : '—' },
      { label: 'ERA', value: innings ? (er * 9 / innings).toFixed(2) : '—' },
      { label: 'WHIP', value: innings ? ((walksAllowed + hitsAllowed) / innings).toFixed(2) : '—' },
      { label: 'K%', value: percent(strikeoutsPitched, battersFaced) },
      { label: 'BB%', value: percent(walksAllowed, battersFaced) },
      { label: 'W%', value: wins + losses ? percent(wins, wins + losses) : '—' },
    ]
  }
  return [
    { label: 'AVG', value: ab ? (hits / ab).toFixed(3).replace(/^0/, '') : '—' },
    { label: 'OBP', value: obpDen ? ((hits + bb + hbp) / obpDen).toFixed(3).replace(/^0/, '') : '—' },
    { label: 'SLG', value: slg == null ? '—' : slg.toFixed(3).replace(/^0/, '') },
    { label: 'HR', value: hr },
    { label: 'SO%', value: percent(so, pa) },
    { label: 'PA', value: pa },
  ]
}

function jumpToSection(sectionId) {
  globalThis.document?.getElementById(sectionId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function PlayerSectionNav({ sections }) {
  if (!sections.length) return null
  return (
    <nav aria-label="Player sections" className="border border-rule bg-paper-raised px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-faint">On this page</span>
        {sections.map((section) => (
          <button
            key={section.id}
            type="button"
            onClick={() => jumpToSection(section.id)}
            className="border border-rule bg-paper px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink transition hover:border-link hover:text-link"
          >
            {section.label}
          </button>
        ))}
      </div>
    </nav>
  )
}

/**
 * Player profile detail page.
 */
function Player() {
  const { playerId } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const player = useJson(`/api/players/${playerId}`, { deps: [playerId] })
  const transactions = useJson(`/api/transactions?player_id=${playerId}&limit=10`, { deps: [playerId] })
  const seasonState = useJson('/api/season/state')
  const parkAdjusted = searchParams.get('parkAdjusted') === '1' || searchParams.get('parkAdjusted') === 'true'
  const showRate = (row, key, digits) => formatDecimal(parkAdjustedNumber(row, key, parkAdjusted), digits)

  if (player.loading && !player.data) {
    return <LoadingState label="Loading player dossier..." />
  }

  if (player.error) {
    return <ErrorState error={player.error} onRetry={player.reload} />
  }

  if (!player.data) {
    return <EmptyState title="Player missing" description="The requested player could not be found." />
  }

  const pitcher = isPitcher(player.data.position)
  const twoWay = isTwoWayPlayer(player.data)
  const playedSeasons = (player.data.career_stats || []).filter(rowHasPlayingTime)
  const yearBounds = careerYearBounds(player.data.career_stats, player.data.tournament_stats, {
    currentSeason: seasonState.data?.season,
    retired: Boolean(player.data.retired_season),
  })
  const statFilters = parsePlayerStatFilters(searchParams)
  const statView = buildPlayerStatTable({
    careerStats: player.data.career_stats,
    tournamentStats: player.data.tournament_stats,
    splitStats: player.data.split_stats,
    filters: statFilters,
    bounds: yearBounds,
    role: twoWay ? 'two-way' : pitcher ? 'pitching' : 'batting',
  })
  const showFielding = fieldingStatsRecorded(player.data.career_stats)

  function commitStatFilters(partial) {
    const params = new URLSearchParams(searchParams)
    writePlayerStatFilters(params, { ...statFilters, ...partial }, { bounds: yearBounds })
    setSearchParams(params)
  }

  function setYear(key, raw) {
    if (raw === '') {
      commitStatFilters({ [key]: null })
      return
    }
    const parsed = Number(raw)
    if (Number.isInteger(parsed)) {
      commitStatFilters({ [key]: parsed })
    }
  }

  function setParkAdjusted(checked) {
    const params = new URLSearchParams(searchParams)
    if (checked) params.set('parkAdjusted', '1')
    else params.delete('parkAdjusted')
    setSearchParams(params)
  }

  const latestSkills = player.data.skills_history?.[0]
  const nationalityEntries = player.data.nationalities?.length
    ? player.data.nationalities
    : player.data.nationality
      ? [
          {
            name: player.data.nationality,
            abbreviation: player.data.nationality_abbreviation,
            team_id: player.data.nationalities?.[0]?.team_id,
            nation_id: player.data.nation_id,
          },
        ]
      : []
  const nationalityLabel = player.data.nationality || 'Unknown'
  const eligibleNts = player.data.eligible_nts || []
  const switchMode = player.data.nt_switch_mode
  const eligibleLabel = eligibleNts.length
    ? eligibleNts
        .map((entry) => {
          if (entry.available) return entry.name
          if (!switchMode || switchMode === 'season') return `${entry.name} (not this season)`
          return `${entry.name} (locked out)`
        })
        .join(' · ')
    : nationalityLabel
  const primaryNationHref = nationalityEntries.find((entry) => entry?.nation_id)?.nation_id
    ? `/nations/${nationalityEntries.find((entry) => entry?.nation_id).nation_id}`
    : nationalityEntries.find((entry) => entry?.id)?.id
      ? `/nations/${nationalityEntries.find((entry) => entry?.id).id}`
      : null
  const faPrefs = player.data.fa_preferences
  const faOffers = Array.isArray(player.data.fa_offers) ? player.data.fa_offers : []
  const showFaPanel = Boolean(faPrefs) || faOffers.length > 0 || player.data.player_status === 'free_agent'
  const faWeightList = faPrefs ? faWeightRows(faPrefs) : []
  const faHardNos = faPrefs ? summarizeFaNos(faPrefs.hard_nos, { hard: true }) : []
  const faSoftNos = faPrefs ? summarizeFaNos(faPrefs.soft_nos) : []
  const faExactLines = faPrefs ? exactFaPreferenceLines(faPrefs) : []
  const currentContractCopy = describeCurrentContract(player.data.current_contract, player.data)

  const statusValue = player.data.retired_season
    ? `Retired (${player.data.retired_season})`
    : player.data.player_status === 'amateur'
      ? 'Amateur'
      : player.data.player_status === 'free_agent'
        ? 'Free agent'
        : player.data.is_active
          ? 'Active'
          : 'Inactive'
  const statusTone = player.data.retired_season
    ? 'warning'
    : player.data.player_status === 'amateur' || player.data.player_status === 'free_agent'
      ? 'accent'
      : player.data.is_active
        ? 'success'
        : 'default'
  const clubLabel = player.data.team
    ? teamName(player.data.team)
    : player.data.player_status === 'amateur'
      ? 'Amateur'
      : 'Free agent'
  const hasHonors =
    (player.data.retired_numbers || []).length > 0 ||
    Boolean(player.data.hall_of_fame) ||
    (player.data.trophy_case || []).length > 0 ||
    (player.data.awards || []).length > 0 ||
    (player.data.milestones || []).length > 0
  const birthNation = player.data.birth_nation || nationalityEntries.find((entry) => entry?.primary)?.name || ''
  const birthplaceLabel = player.data.birthplace
    ? birthNation
      ? `${player.data.birthplace}, ${birthNation}`
      : player.data.birthplace
    : birthNation || '—'
  const nationalTeamLabel = player.data.nt_duty_status || nationalityLabel || '—'
  const skillValue = (key) => {
    const value = latestSkills?.[key]
    return value == null || value === '' ? '—' : value
  }
  const skillItems = (keys) =>
    keys.map(([key, label]) => ({
      label,
      value: skillValue(key),
    }))
  const pageSections = [
    { id: 'player-identity', label: 'Identity' },
    ...(showFaPanel ? [{ id: 'player-fa', label: 'Free agency' }] : []),
    { id: 'player-skills', label: 'Skills' },
    { id: 'player-stats', label: 'Stats' },
    ...(hasHonors ? [{ id: 'player-trophies', label: 'Trophy case' }] : []),
    { id: 'player-ledger', label: 'Transactions' },
  ]

  return (
    <div className="space-y-6">
      <PageHeader
        showBack
        backFallback="/players"
        eyebrow="Player Detail"
        title={player.data.name}
        subtitle={`${player.data.position} · ${clubLabel} · age ${player.data.age || '—'}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <EditButton to={`/players/${playerId}/edit`} />
            <Link
              to={`/players/${playerId}/edit-skills`}
              className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
            >
              Edit skills
            </Link>
          </div>
        }
      />

      <PlayerSectionNav sections={pageSections} />

      <section
        id="player-identity"
        className="scroll-mt-24 space-y-4 border border-rule bg-paper-raised p-5"
        style={player.data.team ? getBrandPanelStyle(player.data.team) : undefined}
      >
        <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 space-y-4">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">Identity</p>
              <h2 className="mt-1 font-display text-3xl font-bold tracking-tight text-ink sm:text-4xl">
                {player.data.name}
              </h2>
              <p className="mt-2 text-sm text-ink-muted">
                {player.data.position}
                {twoWay ? ' · Two-way' : ''}
                {' · '}
                Bats {player.data.bats} / Throws {player.data.throws}
                {player.data.birthplace ? ` · ${player.data.birthplace}` : ''}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <PillBadge label="Pos" value={player.data.position} tone="accent" />
              {twoWay ? <PillBadge label="Role" value="Two-way" tone="accent" /> : null}
              <PillBadge label="Status" value={statusValue} tone={statusTone} />
              <PillBadge label="Age" value={String(player.data.age || '—')} />
              <PillBadge label="B/T" value={`${player.data.bats}/${player.data.throws}`} />
              {nationalityLabel ? (
                primaryNationHref ? (
                  <Link to={primaryNationHref} className="transition hover:brightness-95" title={`Open ${nationalityLabel}`}>
                    <PillBadge label="Nation" value={nationalityLabel} tone="accent" />
                  </Link>
                ) : (
                  <PillBadge label="Nation" value={nationalityLabel} />
                )
              ) : null}
            </div>
            <div className="space-y-2">
              <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                {nationalityEntries.length > 1 ? 'Nationalities' : 'Nationality'}
              </p>
              <NationalitiesMark nationalities={nationalityEntries} fallbackLabel="Unknown" />
            </div>
          </div>
          <div className="shrink-0 border border-rule bg-paper-deep/80 p-4">
            {player.data.team ? (
              <TeamMark team={player.data.team} size="lg" showName link />
            ) : (
              <div className="min-w-[10rem]">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">Club</p>
                <p className="mt-2 font-display text-xl font-bold text-ink">{clubLabel}</p>
                <p className="mt-1 text-xs text-ink-muted">
                  {player.data.player_status === 'amateur'
                    ? 'Unsigned — not on a pro club roster'
                    : 'Unsigned pro — clubs can sign them in the offseason'}
                </p>
              </div>
            )}
          </div>
        </div>

        <IdentityRow
          items={[
            {
              label: 'Team',
              value: player.data.team ? (
                <TeamMark team={player.data.team} size="xs" showName link className="mt-1" />
              ) : (
                clubLabel
              ),
            },
            { label: 'National team', value: nationalTeamLabel },
            { label: 'National team options', value: eligibleLabel },
            { label: 'Birthplace', value: birthplaceLabel },
            { label: 'Last scout season', value: latestSkills?.season || '—' },
            { label: 'Career seasons', value: playedSeasons.length },
          ]}
        />
        <IdentityRow
          items={[
            { label: 'Trophies', value: player.data.trophy_case?.length || 0 },
            { label: 'Awards', value: player.data.awards?.length || 0 },
            { label: 'Milestones', value: player.data.milestones?.length || 0 },
            { label: 'Number retired', value: player.data.retired_numbers?.length || 0 },
            {
              label: 'Hall of Fame',
              value: player.data.hall_of_fame ? `Class of ${player.data.hall_of_fame.class_season}` : 'No',
            },
            { label: 'Retired', value: player.data.retired_season || 'No' },
          ]}
        />
        {twoWay || !pitcher ? (
          <IdentityRow
            items={skillItems([
              ['overall', 'Overall'],
              ['contact', 'Contact'],
              ['power', 'Power'],
              ['eye', 'Eye'],
              ['speed', 'Speed'],
              ['defense', 'Defense'],
            ])}
          />
        ) : null}
        {twoWay || pitcher ? (
          <IdentityRow
            items={skillItems([
              ['overall', 'Overall'],
              ['stuff', 'Stuff'],
              ['control', 'Control'],
              ['velocity', 'Velo'],
              ['stamina', 'Stamina'],
              ['defense', 'Defense'],
            ])}
          />
        ) : null}
        {twoWay || !pitcher ? <IdentityRow items={careerSnapshot(playedSeasons, 'batting')} /> : null}
        {twoWay || pitcher ? <IdentityRow items={careerSnapshot(playedSeasons, 'pitching')} /> : null}
      </section>

      {showFaPanel ? (
        <Panel
          id="player-fa"
          className="scroll-mt-24"
          title="Free-agency preferences"
          subtitle="Current contract, club offers on the table, and the exact deal this player wants."
        >
          <div className="space-y-6 text-base text-ink">
            <div className="border border-rule bg-paper-raised p-4">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                Current contract
              </p>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                {currentContractCopy.teamId ? (
                  <EntityLink type="team" id={currentContractCopy.teamId}>
                    {currentContractCopy.teamName}
                  </EntityLink>
                ) : (
                  <p className="font-semibold">{currentContractCopy.headline}</p>
                )}
                {currentContractCopy.teamId ? (
                  <span className="font-semibold tabular-nums">{currentContractCopy.headline}</span>
                ) : null}
              </div>
              <p className="mt-1 text-sm text-ink-muted">{currentContractCopy.detail}</p>
            </div>
            <div className="border border-rule bg-paper-raised p-4">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                Club offers
              </p>
              <p className="mb-3 text-sm text-ink-muted">
                Read-only contract terms from clubs. Years, AAV, total, and payroll band.
              </p>
              {faOffers.length ? (
                <ul className="space-y-2">
                  {faOffers.map((offer) => (
                    <li key={offer.id || `${offer.team_id}-${offer.season}`} className="border border-rule bg-paper px-4 py-3">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <EntityLink type="team" id={offer.team_id}>
                          {offer.team_name || `Club ${offer.team_id}`}
                        </EntityLink>
                        <span className="font-semibold tabular-nums">
                          {offer.years}yr · {formatContractMoney(offer.aav)} AAV · {formatContractMoney(offer.total)}
                        </span>
                      </div>
                      <p className="mt-1 text-sm text-ink-muted">
                        Payroll band {offer.payroll_band || '—'}
                        {offer.season ? ` · ${offer.season}` : ''}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No club offers on the table.</p>
              )}
            </div>
            {faPrefs ? (
              <>
            <p className="text-lg leading-relaxed">{describeFaPreference(faPrefs, faWeightList)}</p>
            <div>
              <p className="mb-2 inline-flex items-center gap-1 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                Ranking shares
                <HelpTip content={FA_SECTION_TIPS.weights} label="About ranking shares" />
              </p>
              <p className="mb-3 text-sm text-ink-muted">
                One row of percentages. Each number is how much that factor counts when ranking offers.
              </p>
              <p className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                {faWeightList.map((row) => (
                  <span key={row.key} className="inline-flex items-center gap-1 whitespace-nowrap">
                    <span className="text-ink">{row.label}</span>
                    <HelpTip content={FA_WEIGHT_TIPS[row.key]} label={`About ${row.label}`} />
                    <span className="font-semibold tabular-nums">{(row.value * 100).toFixed(1)}%</span>
                  </span>
                ))}
              </p>
            </div>
            <div className="border border-rule bg-paper-raised p-4">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                Exact preferences
              </p>
              <p className="mb-3 text-sm text-ink-muted">
                What this player actually wants, separate from the ranking percentages.
              </p>
              <ul className="list-disc space-y-1 pl-5">
                {faExactLines.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="border border-rule bg-paper-raised p-4">
                <p className="mb-2 inline-flex items-center gap-1 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                  Hard nos
                  <HelpTip content={FA_SECTION_TIPS.hardNos} label="About hard nos" />
                </p>
                <p className="mb-2 text-sm text-ink-muted">These reject an offer outright.</p>
                {faHardNos.length ? (
                  <ul className="list-disc space-y-1 pl-5">
                    {faHardNos.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                ) : (
                  <p>No hard nos.</p>
                )}
              </div>
              <div className="border border-rule bg-paper-raised p-4">
                <p className="mb-2 inline-flex items-center gap-1 text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
                  Soft nos
                  <HelpTip content={FA_SECTION_TIPS.softNos} label="About soft nos" />
                </p>
                <p className="mb-2 text-sm text-ink-muted">These lower an offer without automatically rejecting it.</p>
                {faSoftNos.length ? (
                  <ul className="list-disc space-y-1 pl-5">
                    {faSoftNos.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                ) : (
                  <p>No soft nos.</p>
                )}
              </div>
            </div>
              </>
            ) : null}
          </div>
        </Panel>
      ) : null}

      <div id="player-skills" className="scroll-mt-24 space-y-6">
        <Panel
          title="Skills"
          subtitle={
            twoWay
              ? 'Batting and pitching on the 20–80 scale. Green is current; lighter green is potential.'
              : '20–80 scouting scale. Green is current; lighter green is potential.'
          }
        >
          {latestSkills ? (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <PillBadge label="Season" value={String(latestSkills.season)} tone="accent" />
                <PillBadge
                  label="Current"
                  value={String(player.data.current_overall ?? latestSkills.overall)}
                />
                <PillBadge
                  label="Potential"
                  value={String(player.data.potential ?? player.data.max_pot ?? '—')}
                />
                {twoWay ? <PillBadge label="Role" value="Two-way" /> : null}
                {player.data.growth_shape ? (
                  <PillBadge
                    label="Curve"
                    value={GROWTH_LABELS[player.data.growth_shape] || player.data.growth_shape}
                  />
                ) : null}
                {player.data.decline_shape ? (
                  <PillBadge
                    label="Decline"
                    value={DECLINE_LABELS[player.data.decline_shape] || player.data.decline_shape}
                  />
                ) : null}
              </div>
              {player.data.last_season_pt ? (
                <p className="text-sm text-ink-muted">
                  Last season PT ({player.data.last_season_pt.season}):{' '}
                  {player.data.last_season_pt.pa || 0} PA · {formatDecimal(player.data.last_season_pt.ip || 0, 1)} IP
                  {player.data.last_season_pt.minor_pa || player.data.last_season_pt.minor_ip
                    ? ` (minors ${player.data.last_season_pt.minor_pa || 0} PA / ${formatDecimal(player.data.last_season_pt.minor_ip || 0, 1)} IP)`
                    : ''}
                  {' · '}dev ×{formatDecimal(player.data.last_season_pt.development_multiplier ?? 1, 2)}
                  {player.data.last_season_pt.il_days
                    ? ` · IL ${player.data.last_season_pt.il_days}d (injury ×${formatDecimal(player.data.last_season_pt.injury_factor ?? 1, 2)})`
                    : ''}
                </p>
              ) : null}
              {twoWay ? (
                <div className="grid gap-6 md:grid-cols-2">
                  <div>
                    <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">
                      Batting
                    </p>
                    <SkillsBar
                      skills={latestSkills}
                      potentials={player.data.skill_pot}
                      overallPotential={player.data.potential ?? player.data.max_pot}
                      keys={['overall', 'contact', 'power', 'eye', 'speed', 'defense']}
                    />
                  </div>
                  <div>
                    <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">
                      Pitching
                    </p>
                    <SkillsBar
                      skills={latestSkills}
                      potentials={player.data.skill_pot}
                      overallPotential={player.data.potential ?? player.data.max_pot}
                      keys={['overall', 'stuff', 'control', 'velocity', 'stamina', 'defense']}
                    />
                  </div>
                </div>
              ) : (
                <SkillsBar
                  skills={latestSkills}
                  potentials={player.data.skill_pot}
                  overallPotential={player.data.potential ?? player.data.max_pot}
                  keys={
                    isPitcher(player.data.position)
                      ? ['overall', 'stuff', 'control', 'velocity', 'stamina', 'defense']
                      : ['overall', 'contact', 'power', 'eye', 'speed', 'defense']
                  }
                />
              )}
              <div className="mt-4">
                <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">
                  Fielding
                </p>
                <SkillsBar
                  skills={latestSkills}
                  potentials={player.data.skill_pot}
                  overallPotential={player.data.potential ?? player.data.max_pot}
                  keys={['field_range', 'arm', 'glove']}
                  compact
                />
              </div>
            </div>
          ) : (
            <EmptyState title="No scouting grades" description="This player has no tracked skill history yet." />
          )}
        </Panel>

        <Panel
          title="Career curve"
          subtitle="Overall and tools by season. Scroll to zoom, drag to pan. Axis stays 20–80."
        >
          <SkillsTimelineChart
            history={player.data.skills_history || []}
            position={player.data.position}
            isTwoWay={twoWay}
          />
        </Panel>
      </div>

      <Panel
        id="player-stats"
        className="scroll-mt-24"
        title="Stats"
        collapsible={false}
        subtitle={
          statView.split
            ? `${statView.splitLabel} covers league games. Tournament rows stay in the table and are left out of these totals.`
            : 'League seasons and tournament events. Home plus away matches the league line, and vs L plus vs R matches it again.'
        }
      >
        <div className="space-y-4">
          <PlayerStatsFilters
            leagues={statView.competitions.leagues}
            tournaments={statView.competitions.tournaments}
            leagueSelection={statFilters.leagues}
            tournamentSelection={statFilters.tournaments}
            yearStart={statView.years.start}
            yearEnd={statView.years.end}
            onToggleLeague={(id, checked) =>
              commitStatFilters({
                leagues: selectionAfterToggle(statFilters.leagues, statView.competitions.leagues, id, checked),
              })
            }
            onToggleTournament={(id, checked) =>
              commitStatFilters({
                tournaments: selectionAfterToggle(
                  statFilters.tournaments,
                  statView.competitions.tournaments,
                  id,
                  checked,
                ),
              })
            }
            onYearStart={(value) => setYear('yearFrom', value)}
            onYearEnd={(value) => setYear('yearTo', value)}
            split={statView.split}
            onSplit={(split) => commitStatFilters({ split })}
            yearError={statView.years.ok ? '' : 'Start year is after the end year.'}
          />
          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 text-sm text-ink">
              <input
                type="checkbox"
                checked={parkAdjusted}
                onChange={(event) => setParkAdjusted(event.target.checked)}
                aria-label="Park-adjusted rates"
              />
              Park-adjusted rates
            </label>
            {parkAdjusted ? (
              <p className="text-xs text-ink-muted">
                Rate stats use a simple home/road park scalar. Counting stats stay raw.
              </p>
            ) : null}
          </div>
          {!statView.body.length && statView.totals.length ? (
            <p className="text-sm text-ink-muted">No lines in this window. Career stays below for comparison.</p>
          ) : null}
          <div className="overflow-x-auto">
            <DataTable
              rows={statView.rows}
              getRowKey={(row) => row.rowKey}
              emptyText="No stats recorded for this player yet."
              rowClassName={(row) =>
                row.rowKey === 'total-filtered'
                  ? 'bg-paper-deep font-semibold'
                  : row.rowKey === 'total-career'
                    ? 'bg-paper-deep/80 font-semibold'
                    : row.rowKind === 'with'
                      ? 'bg-paper-deep/40 italic'
                      : ''
              }
              columns={[
                { key: 'season', header: 'Season' },
                {
                  key: 'competition',
                  header: 'Competition',
                  render: (row) =>
                    row.competitionHref ? (
                      <Link
                        to={row.competitionHref}
                        className="text-link hover:text-link-hover"
                        title={row.competitionTitle || undefined}
                      >
                        {row.competitionLabel}
                      </Link>
                    ) : (
                      row.competitionLabel || '—'
                    ),
                },
                {
                  key: 'team',
                  header: 'Team',
                  render: (row) =>
                    row.team_id ? (
                      <Link to={`/teams/${row.team_id}`} className="text-link hover:text-link-hover">
                        {row.teamLabel || `Team ${row.team_id}`}
                      </Link>
                    ) : (
                      '—'
                    ),
                },
                { key: 'games', header: 'G', render: (row) => countCell(row, 'games') },
                ...(twoWay || !pitcher
                  ? [
                      { key: 'pa', header: 'PA', render: (row) => countCell(row, 'pa') },
                      { key: 'ab', header: 'AB', render: (row) => countCell(row, 'ab') },
                      { key: 'hits', header: 'H', render: (row) => countCell(row, 'hits') },
                      { key: 'doubles', header: '2B', render: (row) => countCell(row, 'doubles') },
                      { key: 'triples', header: '3B', render: (row) => countCell(row, 'triples') },
                      { key: 'hr', header: 'HR', render: (row) => countCell(row, 'hr') },
                      { key: 'rbi', header: 'RBI', render: (row) => countCell(row, 'rbi') },
                      { key: 'bb', header: 'BB', render: (row) => countCell(row, 'bb') },
                      { key: 'so', header: 'SO', render: (row) => countCell(row, 'so') },
                      { key: 'sb', header: 'SB', render: (row) => countCell(row, 'sb') },
                      { key: 'cs', header: 'CS', render: (row) => countCell(row, 'cs') },
                      { key: 'hbp', header: 'HBP', render: (row) => countCell(row, 'hbp') },
                      { key: 'sf', header: 'SF', render: (row) => countCell(row, 'sf') },
                      { key: 'gdp', header: 'GIDP', render: (row) => countCell(row, 'gdp') },
                      { key: 'ph', header: 'PH', render: (row) => countCell(row, 'ph') },
                      { key: 'pr', header: 'PR', render: (row) => countCell(row, 'pr') },
                      { key: 'errors', header: 'E', render: (row) => countCell(row, 'errors') },
                    ]
                  : []),
                ...(showFielding
                  ? [
                      { key: 'putouts', header: 'PO', render: (row) => countCell(row, 'putouts') },
                      { key: 'assists', header: 'A', render: (row) => countCell(row, 'assists') },
                      { key: 'double_plays', header: 'DP', render: (row) => countCell(row, 'double_plays') },
                    ]
                  : []),
                ...(twoWay || !pitcher
                  ? [
                      {
                        key: 'avg',
                        header: 'AVG',
                        render: (row) => (row.statsHidden || row.avg == null ? '—' : showRate(row, 'avg', 3)),
                      },
                      {
                        key: 'obp',
                        header: 'OBP',
                        render: (row) => (row.statsHidden || row.obp == null ? '—' : showRate(row, 'obp', 3)),
                      },
                      {
                        key: 'slg',
                        header: 'SLG',
                        render: (row) => (row.statsHidden || row.slg == null ? '—' : showRate(row, 'slg', 3)),
                      },
                    ]
                  : []),
                ...(twoWay || pitcher
                  ? [
                      { key: 'w', header: 'W', render: (row) => countCell(row, 'w') },
                      { key: 'l', header: 'L', render: (row) => countCell(row, 'l') },
                      { key: 'sv', header: 'SV', render: (row) => countCell(row, 'sv') },
                      { key: 'hld', header: 'HLD', render: (row) => countCell(row, 'hld') },
                      { key: 'bs', header: 'BS', render: (row) => countCell(row, 'bs') },
                      { key: 'cg', header: 'CG', render: (row) => countCell(row, 'cg') },
                      { key: 'sho', header: 'SHO', render: (row) => countCell(row, 'sho') },
                      { key: 'qs', header: 'QS', render: (row) => countCell(row, 'qs') },
                      { key: 'gf', header: 'GF', render: (row) => countCell(row, 'gf') },
                      { key: 'irs', header: 'IRS', render: (row) => countCell(row, 'irs') },
                      {
                        key: 'ip',
                        header: 'IP',
                        render: (row) => (row.statsHidden || row.ip == null ? '—' : formatDecimal(row.ip, 1)),
                      },
                      {
                        key: 'era',
                        header: 'ERA',
                        render: (row) => (row.statsHidden || row.era == null ? '—' : showRate(row, 'era', 2)),
                      },
                      {
                        key: 'whip',
                        header: 'WHIP',
                        render: (row) => (row.statsHidden || row.whip == null ? '—' : showRate(row, 'whip', 2)),
                      },
                    ]
                  : []),
              ]}
            />
          </div>
        </div>
      </Panel>

      {hasHonors ? (
      <div id="player-trophies" className="scroll-mt-24 space-y-6">
        {(player.data.retired_numbers || []).length ? (
          <Panel title="Retired numbers" subtitle="Clubs that retired this player's number.">
            <ul className="space-y-2">
              {player.data.retired_numbers.map((honor) => (
                <li key={`${honor.franchise_id}-${honor.number}`} className="text-sm text-ink">
                  <Link to={`/teams/${honor.franchise_id}`} className="font-semibold text-link hover:text-link-hover">
                    {honor.team_name || 'Club'}
                  </Link>
                  {' '}
                  retired No. {honor.number}
                  {honor.season_retired ? ` in ${honor.season_retired}` : ''}.
                </li>
              ))}
            </ul>
          </Panel>
        ) : null}

        {player.data.hall_of_fame ? (
          <Panel
            title="Hall of Fame"
            subtitle={`Inducted in the Class of ${player.data.hall_of_fame.class_season} · ${Number(player.data.hall_of_fame.points).toFixed(1)} points`}
          >
            <div className="flex flex-wrap items-center gap-3">
              <PillBadge
                label={String(player.data.hall_of_fame.class_season)}
                value={`${Number(player.data.hall_of_fame.points).toFixed(0)} pts`}
                tone="accent"
                to={`/hof/players/${playerId}`}
              />
              <Link
                to={`/hof/players/${playerId}`}
                className="text-sm font-semibold text-accent underline decoration-rule underline-offset-4 hover:text-ink"
              >
                View plaque
              </Link>
              <Link
                to="/hof"
                className="text-sm font-semibold text-accent underline decoration-rule underline-offset-4 hover:text-ink"
              >
                Hall index
              </Link>
            </div>
          </Panel>
        ) : null}

        {(player.data.trophy_case || []).length ? (
          <Panel
            title="Trophy case"
            subtitle="Championships this player had playing time on. Individual awards stay in the list below."
          >
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {player.data.trophy_case.map((trophy) => (
                <div
                  key={`${trophy.season}-${trophy.tournament_id ?? trophy.category}-${trophy.team_id ?? 'none'}`}
                  className="flex min-h-64 flex-col items-center border border-warning/30 bg-warning-soft p-4 text-center"
                >
                  <img
                    src={resolveAssetUrl(trophy.image_path)}
                    alt=""
                    className="h-36 w-full object-contain drop-shadow-[0_10px_18px_rgba(251,191,36,0.18)]"
                  />
                  <p className="mt-3 text-xs font-semibold uppercase tracking-[0.2em] text-warning">
                    {trophy.season}
                  </p>
                  <p className="mt-2 font-semibold text-ink">
                    {trophy.tournament_id ? (
                      <EntityLink type="tournament" id={trophy.tournament_id} className="text-ink hover:text-link-hover">
                        {trophy.name}
                      </EntityLink>
                    ) : (
                      trophy.name
                    )}
                  </p>
                  {trophy.team_id ? (
                    <p className="mt-1 text-xs text-ink-muted">
                      with{' '}
                      <Link to={`/teams/${trophy.team_id}`} className="font-semibold text-link hover:text-link-hover">
                        {trophy.team_abbreviation || trophy.team_name || `Team ${trophy.team_id}`}
                      </Link>
                    </p>
                  ) : null}
                  <p className="mt-1 text-xs text-warning">{String(trophy.category || '').replace(/_/g, ' ')}</p>
                </div>
              ))}
            </div>
          </Panel>
        ) : null}

        {(player.data.awards || []).length ? (
          <Panel title="Awards" subtitle="Season honors linked to this player.">
            <div className="flex flex-wrap gap-2">
              {(player.data.awards || []).map((award) => (
                <PillBadge
                  key={award.id || `${award.season}-${award.award_type}-${award.position || ''}`}
                  label={String(award.season)}
                  value={award.award_label || award.award_type}
                  tone="accent"
                  to={
                    award.league_id
                      ? `/almanac/league/${award.league_id}/season/${award.season}`
                      : award.tournament_id
                        ? `/almanac/tournament/${award.tournament_id}`
                        : null
                  }
                />
              ))}
            </div>
          </Panel>
        ) : null}

        {(player.data.milestones || []).length ? (
          <Panel title="Milestones" subtitle="Career and season landmarks tied to this player.">
            <div className="flex flex-wrap gap-2">
              {(player.data.milestones || []).map((milestone) => (
                <PillBadge
                  key={milestone.id || `${milestone.season}-${milestone.milestone_type}-${milestone.game_id || ''}`}
                  label={String(milestone.season)}
                  value={milestone.milestone_label || milestone.milestone_type}
                  tone="accent"
                  to={milestone.game_id ? `/games/${milestone.game_id}` : null}
                />
              ))}
            </div>
          </Panel>
        ) : null}
      </div>
      ) : null}

      <div id="player-ledger" className="scroll-mt-24">
        <Panel title="Transaction logs" subtitle="Recent signings, retirements, and roster moves involving this player.">
          <div className="overflow-x-auto">
            <DataTable
              rows={transactions.data || []}
              emptyText="No transaction history recorded for this player yet."
              getRowKey={(row) => row.id}
              columns={[
                {
                  key: 'headline',
                  header: 'Event',
                  render: (row) => (
                    <div>
                      <p className="font-semibold text-ink">{row.headline}</p>
                      {row.detail ? <p className="mt-1 text-xs text-ink-muted">{row.detail}</p> : null}
                    </div>
                  ),
                },
                {
                  key: 'type',
                  header: 'Type',
                  render: (row) => <PillBadge value={statusLabel(row.type)} tone="accent" />,
                },
                { key: 'season', header: 'Season' },
                {
                  key: 'team',
                  header: 'Club',
                  render: (row) => <TransactionTeamLink row={row} />,
                },
                {
                  key: 'when',
                  header: 'When',
                  render: (row) => formatSimWhen(row),
                },
              ]}
            />
          </div>
          {(transactions.data || []).length >= 10 ? (
            <p className="mt-3 text-xs text-ink-muted">
              Showing latest 10 entries.{' '}
              <Link to={`/transactions?player_id=${playerId}`} className="font-semibold text-link hover:text-link-hover">
                View full ledger
              </Link>
            </p>
          ) : null}
        </Panel>
      </div>
    </div>
  )
}
export default Player
