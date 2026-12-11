/*
 * Locked sidebar for SIM-316. Hardcoded groups and labels. No editor.
 * Amateurs, Free agents, and Franchise Map are not links.
 * Calendar sits under HOME with Home and News.
 */

export const EDIT_LEAGUE_TABS = [
  { to: '/create-league', label: 'Create', title: 'Write League' },
  { to: '/franchise-map?mode=expansion', label: 'Expand' },
  { to: '/franchise-map?mode=realignment', label: 'Realign' },
  { to: '/franchise-map?mode=relocation', label: 'Relocate' },
]

const BIG_XII_PATH = '/tournaments/family/bigxii'

const BASE_GROUPS = [
  {
    title: 'HOME',
    items: [
      { to: '/', label: 'Home' },
      { to: '/calendar', label: 'Calendar' },
      { to: '/schedule', label: 'Schedule' },
      { to: '/news', label: 'News' },
    ],
  },
  {
    title: 'CLUB',
    items: [
      { to: '/standings', label: 'Standings' },
      { to: '/tournaments?scope=playoffs', label: 'Playoffs' },
      { to: '/tournaments?scope=club', label: 'Tournaments' },
      { to: '/club-rankings', label: 'Power Rankings' },
      { to: '/leagues', label: 'Leagues' },
      { to: '/teams', label: 'Teams' },
    ],
  },
  {
    title: 'INTERNATIONAL',
    items: [
      { to: '/tournaments?scope=national', label: 'Tournaments' },
      { to: BIG_XII_PATH, label: 'Big XII Tables' },
      { to: '/nations', label: 'Rankings' },
    ],
  },
  {
    title: 'PLAYERS',
    items: [
      { to: '/leaderboards', label: 'Leaderboards' },
      { to: '/players', label: 'Player List' },
    ],
  },
  {
    title: 'HISTORY',
    items: [
      { to: '/history', label: 'History' },
      { to: '/yearly-report', label: 'Yearly Report' },
      { to: '/hof', label: 'Hall of Fame' },
      { to: '/transactions', label: 'Transaction Log' },
    ],
  },
  {
    title: 'SETTINGS',
    items: [
      { kind: 'edit-league', label: 'Edit League' },
      { to: '/create-tournament', label: 'Create Tournament' },
      { to: '/create-regions', label: 'Edit Regions' },
      { to: '/world-rules', label: 'Edit Rules' },
      { to: '/logo-management', label: 'Logo Management' },
      { to: '/parks', label: 'Edit Ballparks' },
      { to: '/results/latest', label: 'Latest Result' },
    ],
  },
]

/**
 * True when this world already has a Big XII ladder edition.
 */
export function ladderHasStarted(tournaments) {
  return (tournaments || []).some((row) => row?.family_key === 'wbl' || row?.type === 'wbl')
}

/**
 * Keep the Big XII link unless the world says the ladder has never started.
 * A future `wbl_enabled` flag is read when present and is not created here.
 * An existing ladder stays visible (grandfather) even if that flag is off.
 */
export function bigXiiNavVisible({ tournaments, tournamentsLoaded = false, worldActive = null } = {}) {
  if (ladderHasStarted(tournaments)) {
    return true
  }
  // SIM-318: world status says whether a ladder exists, including after the flag is turned off.
  if (worldActive && worldActive.wbl_started === true) {
    return true
  }
  if (worldActive && worldActive.wbl_started === false) {
    return false
  }
  if (worldActive && worldActive.wbl_enabled === true) {
    return true
  }
  if (worldActive && worldActive.wbl_enabled === false) {
    return false
  }
  if (tournamentsLoaded && Array.isArray(tournaments)) {
    return false
  }
  return true
}

/**
 * Sidebar groups with Big XII omitted only when the ladder has never started.
 */
export function sidebarGroups(options) {
  const showBigXii = bigXiiNavVisible(options)
  if (showBigXii) {
    return BASE_GROUPS
  }
  return BASE_GROUPS.map((group) => {
    if (group.title !== 'INTERNATIONAL') {
      return group
    }
    return {
      ...group,
      items: group.items.filter((item) => item.to !== BIG_XII_PATH),
    }
  })
}

/**
 * Active state for a nav href, including tournament `scope` and franchise-map `mode`.
 */
export function navItemIsActive(to, location) {
  const [path, query] = String(to).split('?')
  const expected = new URLSearchParams(query || '')
  const actual = new URLSearchParams(location?.search || '')
  const scope = expected.get('scope')
  const mode = expected.get('mode')
  if (path === '/') {
    return location?.pathname === '/'
  }
  if (scope) {
    return location?.pathname === '/tournaments' && actual.get('scope') === scope
  }
  if (mode) {
    return location?.pathname === path && actual.get('mode') === mode
  }
  if (path === '/nations') {
    return location?.pathname === '/nations' || location?.pathname?.startsWith('/nations/')
  }
  if (path === '/players') {
    return location?.pathname === '/players' || location?.pathname?.startsWith('/players/')
  }
  return location?.pathname === path || location?.pathname?.startsWith(`${path}/`)
}
