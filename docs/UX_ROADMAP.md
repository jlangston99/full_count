# UX Roadmap — Validated (User Feedback)

> **Status: deferred / concept.** This is the historical validation snapshot for the original UX assessment, not a current feature checklist. “Done” below means the original assessment item was addressed at the time; verify current behavior in the code/docs index. Remaining ideas are backlog candidates, not commitments.

## Confirmed persona

- **Commissioner** of the whole federation (not single-team GM)
- **#1 loop:** Sim-and-review
- **Home** is the right landing; should emphasize **team performance** over players
- **Desktop only** — mobile sidebar polish is low priority
- **Always live in current season** on main views; **History** section for past years

## User priority matrix

| Item | User priority | Status |
|------|---------------|--------|
| Working edit buttons (team/league/player PATCH) | P0 | Done |
| Improve players directory | P0 | Done — current-season sheet, more columns |
| Qualifier assign UI | P0 | Done — GAC berths |
| Unified commish season feel | P1 | Done — Home current season; History archive separate |
| Rich standings (W-L, Pct, GB, R, RA, Diff) | P1 | Done |
| News for league/bracket wins | P2 | Done — `/news` |
| Team honors / history | P2 | Done — `/history`, team honors API |
| Bracket logos + inline games | P2 | Done — SeriesView always expanded in brackets |
| Post-sim landing (headlines + game links) | P0 | Done — SimNotice, Home, Latest Results, News |
| Calendar deep links to standings/tournaments | P2 | Done — phase row opens specific tournament when available |
| Latest Results commissioner view | P2 | Done — headlines/games; raw JSON dev-only |
| Collapsible sidebar (mobile) | P2 | Done — hamburger + overlay below xl |
| Post-sim landing wireframe | P2 | Done — championship headlines surfaced aggressively |
| Focus pin | Skip | Removed — improve Home instead |
| GM mode | Skip | Not planned |

## Plan implementation status (UX Assessment)

All validated priorities from the UX assessment plan are implemented:

- **P0** Post-sim landing with championship headlines, game/box-score links, News feed
- **P0** Working edit forms (team, league, player PATCH)
- **P1** Commissioner Home (current season, team standings, news snippet)
- **P1** Season filter on Calendar, Standings, Leaderboards, GAC Berths; History for archives
- **P1** Players directory in sidebar at `/players`
- **P2** Calendar phase → standings, qualifiers, or active tournament
- **P2** GAC qualifier assignment UI
- **P2** News + History for championships
- **P2** Rich standings columns (W-L, Pct, GB, R, RA, Diff)
- **Skipped** Focus pin, GM mode (per user validation)

## Next backlog

1. Wire PATCH for player skills (separate from profile edit)
2. Performance: cache `useJson` responses in sessionStorage for large tables
3. League detail season filter when viewing historical league pages from History
4. Remove or gate remaining authoring debug panels (Payload Preview) behind dev flag
5. Tournament list cleanup — remove "Clear test events" when not in dev

## Validation checklist

- [x] Commissioner persona
- [x] Sim-and-review loop preserved
- [x] Edit saves work
- [x] Qualifier assignment works
- [ ] User confirms News/History content is sufficient for championship tracking
- [ ] User confirms standings columns meet "excel-like" needs
