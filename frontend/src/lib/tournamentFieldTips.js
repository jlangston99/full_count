/*
 * FILE GUIDE — tournamentFieldTips.js
 * What this is: Shared HelpTip copy for Create/Edit Tournament dense fields.
 * What the user sees: Hover/focus tips on tournament authoring controls.
 * API endpoints: None — display copy only.
 */

/** Create and Edit Tournament tip strings, including option-by-option select help. */
export const CREATE_TOURNAMENT_TIPS = {
  abbreviation:
    'Shown in the tournament directory and used for logo autofill (e.g. WC, OLY, WWF).',
  prestige:
    'How important the event is. Higher prestige scales Elo swings and Legacy placement pots (default 5).',
  type: 'International: national-team event. Postseason I / Postseason II: a league playoff window. GAC: Global Assembly of Champions. League Cup: clubs from attached leagues. Type also drives calendar timing.',
  teamSourceUnlocked:
    'Club teams: invite league clubs. National teams: invite nations (World Baseball Classic-style or friendlies).',
  ageBand:
    'Open: senior event. U18: 18-and-under. U21: 21-and-under. Leave open for a senior event. There is no U15.',
  season: 'Calendar year this edition runs in.',
  calendarPosition:
    'Pick the slot on the season calendar. Default places the event immediately before league play. 1st places the event at the start of the year. After X before Y slots it between those neighbors. Leaving the current spot keeps this edition where it already sits.',
  status:
    'Upcoming = not started (usual for new events). Active = in progress. Complete = finished for this season.',
  logoPath:
    'Leave blank to auto-pick from the tournament name under logos/tournaments. Set a path only to force a specific asset.',
  recurring:
    'Turn on for events that return every N years (World Baseball Classic every 4, yearly cups every 1).',
  cadence: 'Years between editions. 1 = every season; 4 = every four seasons.',
  stageFormat:
    'Pool Play: round-robin groups. Swiss Race: race to a win/loss cutoff. Swiss (fixed rounds): a set number of Swiss rounds. Single / Double / Triple Elimination: knockout brackets. Best-of Series: one standalone series.',
  stageStatus:
    'Pending: not started. Active: games are simming. Complete: this stage is finished.',
  bracketRound:
    'Only needed once a bracket is live — which round is in progress (1 = first round). Leave blank for new upcoming stages.',
  fromGroup:
    'Which pool this rule reads. A named group reads only that pool. ALL GROUPS repeats the same rule for every named group (e.g. top 2 from each).',
  advancementType:
    'top_n: best N from the pool. rank_n: one specific place. winner: bracket victor. series_winner: series victor. round_winners: clubs that won that round. race_qualified: clubs that hit the Swiss win cutoff. Unused types like loser are unreliable.',
  advancementSpots:
    'How many clubs or nations this single rule moves to the destination stage (e.g. 2 = top two from the chosen group).',
  toStage:
    'Destination stage number inside this tournament (1 = first stage). Must match an existing stage’s order.',
  toGroup:
    'Optional pool name in the destination stage. None: one ungrouped field. ALL GROUPS: spread into every destination pool. A named group: only that pool.',
  berthDestination:
    'Which tournament series earns a slot from this event’s finishers — this series or another.',
  berthEdition:
    'This edition: same-year destination. Next edition: the following destination until this event plays again.',
  berthType:
    'tournament_winner: champion. tournament_runner_up: finalist. tournament_top_n: top N from this event. league_champion / league_runner_up / league_top_n / league_at_large: league-table finishers. defending_champion: last winner. user_assigned: you pick the club later.',
  berthSpots: 'How many clubs or nations this berth places into the destination tournament.',
}

/** Edit Tournament reuses the same option-by-option copy as Create. */
export const EDIT_TOURNAMENT_TIPS = {
  ...CREATE_TOURNAMENT_TIPS,
}
