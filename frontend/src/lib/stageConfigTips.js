/*
 * FILE GUIDE — stageConfigTips.js
 * What this is: Shared HelpTip copy for Create/Edit Tournament stage-config knobs.
 * What the user sees: Hover/focus tips on pool, Swiss, and bracket stage fields.
 * API endpoints: None — display copy only.
 */

export const STAGE_CONFIG_TIPS = {
  gamesPerPair:
    'How many games each poolmate plays. 1 = once. 2 = home-and-home. Example: a 4-team pool with 2 games each means every club plays 6 pool games.',
  winsToAdvance:
    'Swiss race: clubs that reach this many wins leave the race as qualifiers. Example: 4 matches the World Cup Stage 1 default.',
  lossesToEliminate:
    'Swiss race: clubs that reach this many losses are out. Example: 4 matches the World Cup Stage 1 default.',
  swissRounds:
    'Fixed Swiss: how many rounds every remaining club plays. Example: 5 means five same-record pairings. Prefer Swiss race when you want win/loss cutoffs.',
  teamCount:
    'Optional bracket size hint. Example: 8 means an eight-club tree. Leave blank to use the clubs that actually advance.',
  seeded:
    'Yes places clubs by seed before games start. No draws a random first-round placement. Re-pairing later rounds is a separate pairing-mode setting.',
  seriesLength:
    'Best-of length for a normal bracket series. 7 = first to 4 wins. 1 = a single game. Example: Best of 5 is first to 3.',
  pairingMode:
    'Re-pair by seed each round: survivors are ordered by the re-seed metric and paired again. Fixed bracket paths keep the original tree slots even after upsets.',
  seedingInitial:
    'How the field is seeded when it enters this bracket. National ranking: national Elo. Club power: club Elo. League standing: table order. Random: shuffle. Pool finish: keep A1 / B3 place labels. Split bracket: send finish bands into winners, middle, and losers seed ranges. Preserve entry seeds: keep seeds from the previous stage. Legacy last-round and cross-pool interweave stay for stored stages.',
  poolPlacement:
    'Used with pool-finish seeding. Same pool: each group stays in its own bracket region (A1 vs An). Pool partners: pair groups in twos (A1 vs Bn). Avoid pools: delay same-group rematches using the 4- and 8-pool layouts.',
  reseedMetric:
    'When re-pairing, which ranking is used. Entry seed keeps the original number. National ranking, club power, league standing, and pool finish re-order survivors. Random shuffles before the next round.',
  shuffleWithinBand:
    'On: clubs that share the same pool-finish band are shuffled before seeds are assigned. Off: a stable order inside the band.',
  orderBandByStageRecord:
    'On: inside a finish band, clubs are ordered by record in the prior stage. Off: the band keeps its other order.',
  playInByes:
    'Top seeds that skip the play-in round and wait for play-in winners. Example: 4 byes means seeds 1–4 wait, and the lower seeds play in.',
  winnersSeeds:
    'How many top seeds start in the winners bracket. Example: 8 sends seeds 1–8 to the winners side; remaining seeds start elsewhere.',
  middleSeeds:
    'Triple elimination only: how many next seeds start in the middle bracket (L1). Example: 4 with winners seeds 8 puts seeds 9–12 in the middle path.',
  pairing:
    'Standard: ordinary first-round pairs. Cross-group play-in: play-in games pair clubs from different groups instead of a same-group rematch.',
  independentBracketCount:
    'Leave blank for one tree. Example: 16 splits the field into sixteen mini-brackets that play separately.',
  teamsPerBracket:
    'Clubs in each mini-bracket. Must be a power of two. Example: 4 means four clubs per independent tree.',
  noGrandFinals:
    'On: each mini-bracket sends both the winners-bracket champion and the losers-bracket champion onward, with no grand final. Off: one champion per mini-bracket.',
  poolFinish:
    'The place this rule maps. Example: 1 is the pool winner. Use a row per place you want to send to a path.',
  entryPath:
    'Where that pool place starts. Winners: winners bracket. Losers: losers bracket. Triple elim also has Middle (L1). Example: place 1 → winners, place 3 → losers.',
  homeAdvantage:
    'Who is home in series games. Higher seed: the better seed hosts. Division winner: the division champ hosts. Better record after round 1: the stronger record after the first round hosts later games.',
  seriesHomePattern:
    'H/A layout for a series. H = home, A = away. HAH is home-away-home. Engine default uses the usual pattern for the series length. Custom pattern lets you type letters.',
  grandFinalGames:
    'Best-of length for a double-elim grand final. Blank uses the stage series length. Example: 7 means first to 4 in the final.',
  advanceAfterRound:
    'Stop this stage after the numbered round and advance the remaining clubs. Example: 1 ends a play-in after one round.',
  divisionalMatchups:
    'Off: ordinary seed pairing. Avoid: higher seeds pick remaining lower seeds from other divisions when possible. Encourage: higher seeds pick remaining lower seeds from the same division when possible. Example: Avoid keeps two division mates from meeting in round 1 if another opponent is left.',
  customHomePattern:
    'Letters H and A only, one per series game. Example: HHAAHAH is a best-of-7 home/away layout.',
}
