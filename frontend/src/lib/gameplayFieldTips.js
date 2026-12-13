/*
 * FILE GUIDE — gameplayFieldTips.js
 * What this is: Shared HelpTip copy for standings, brackets, calendar, and results.
 * What the user sees: Hover/focus explanations of abbreviations and calendar modes.
 * API endpoints: None — display copy only.
 */

export const STANDINGS_TIPS = {
  winPct: 'Winning percentage: wins divided by games played. Example: 10–5 is .667.',
  gamesBack:
    'Games behind the leader. The first-place club shows an em dash. Example: 2.5 means two and a half games back.',
  power: 'Club power Elo rating (start 1500). Updates after club league and tournament games.',
  powerRank: 'Global club power rank from that Elo. Separate from nation Elo. 1 is the strongest club.',
  runs: 'Runs scored in this standings window.',
  runsAllowed: 'Runs allowed in this standings window.',
  runDiff: 'Run differential: runs scored minus runs allowed. Example: +12 means 12 more runs scored than allowed.',
  divisionRecord: 'Wins and losses against clubs in the same division.',
  poolRunDiff: 'Run differential in this pool: runs scored minus runs allowed.',
}

export const BRACKET_TIPS = {
  seeds:
    'Shows each club’s seed on the matchup. Lower numbers are stronger seeds. Example: 1 is the top seed. Club playoffs also place that better seed on the top row.',
  tbd: 'To be determined. This slot is filled when the feeding series produces a winner.',
  seriesLength: 'FT4 means first to 4 wins (a best-of-7 series). 1G is a single game.',
  gameColumns: 'G1 is game 1 of the series. The last number, Σ, is series wins so far.',
  losses: 'The number in parentheses is bracket losses so far. Example: (1) has lost once in this double-elim event.',
}

export const CALENDAR_TIPS = {
  confirm:
    'Confirm offseason applies promotions, relegations, baseball quality, and player development, then leaves the offseason. Moving a calendar slot only changes what the sim runs next; it does not apply those offseason changes.',
  position:
    'Pick a slot to change what the sim runs next. This reorders the year. It does not Confirm the offseason or sim games by itself.',
  current:
    'The highlighted row is the event the sim will run next. Click a row to open that event.',
}

export const RESULTS_TIPS = {
  twoB: 'Doubles.',
  threeB: 'Triples.',
  hbp: 'Hit by pitch. The batter reaches first; it is not an at-bat.',
  sf: 'Sacrifice fly. A fly out that scores a runner from third.',
  gidp: 'Grounded into a double play.',
  ph: 'Pinch-hit plate appearances.',
  cs: 'Caught stealing.',
  inn: 'Inning the pitcher entered. Example: 7 means the reliever came on in the 7th.',
  er: 'Earned runs charged to the pitcher.',
  irs: 'Inherited runners who later scored after this pitcher entered.',
  decision:
    'Pitcher decision marks: W win, L loss, SV save, HLD hold, BS blown save, CG complete game, SHO shutout, QS quality start, GF games finished.',
  linescoreRuns: 'Total runs for that club.',
  count: 'Balls and strikes before the outcome. Example: 2-1 is two balls and one strike.',
  seriesGame: 'Game number in the series. Example: G3 is the third game.',
}

/** Header-help items for league standings tables. */
export const STANDINGS_ABBR_TIPS = [
  { label: 'Win%', tip: STANDINGS_TIPS.winPct },
  { label: 'GB', tip: STANDINGS_TIPS.gamesBack },
  { label: 'Power', tip: STANDINGS_TIPS.power },
  { label: 'Pwr#', tip: STANDINGS_TIPS.powerRank },
  { label: 'R', tip: STANDINGS_TIPS.runs },
  { label: 'RA', tip: STANDINGS_TIPS.runsAllowed },
  { label: 'RDiff', tip: STANDINGS_TIPS.runDiff },
  { label: 'DIV', tip: STANDINGS_TIPS.divisionRecord },
]

export const POOL_STANDINGS_ABBR_TIPS = [
  { label: 'Win%', tip: STANDINGS_TIPS.winPct },
  { label: 'RD', tip: STANDINGS_TIPS.poolRunDiff },
]

export const BOX_SCORE_BATTING_ABBR_TIPS = [
  { label: '2B', tip: RESULTS_TIPS.twoB },
  { label: '3B', tip: RESULTS_TIPS.threeB },
  { label: 'HBP', tip: RESULTS_TIPS.hbp },
  { label: 'SF', tip: RESULTS_TIPS.sf },
  { label: 'GIDP', tip: RESULTS_TIPS.gidp },
  { label: 'PH', tip: RESULTS_TIPS.ph },
  { label: 'CS', tip: RESULTS_TIPS.cs },
]

export const BOX_SCORE_PITCHING_ABBR_TIPS = [
  { label: 'Inn', tip: RESULTS_TIPS.inn },
  { label: 'ER', tip: RESULTS_TIPS.er },
  { label: 'IRS', tip: RESULTS_TIPS.irs },
  { label: 'Marks', tip: RESULTS_TIPS.decision },
]
