# Super Test Template — Coverage Inventory & 5-Season Checklist

**Epic:** [SIM-386](https://baseballsimgame.atlassian.net/browse/SIM-386) · **Phase 1:** [SIM-387](https://baseballsimgame.atlassian.net/browse/SIM-387) · **Phase 7:** [SIM-393](https://baseballsimgame.atlassian.net/browse/SIM-393)

**Short play guide:** [super-test-play-guide.md](super-test-play-guide.md) — start there for the ≤5-season run; this file is the full matrix + season scripts.

Play companion for the commissioner Super Test save. Use this while playing (fun first, tick boxes second). Do **not** rewrite the template mid-run unless authorship itself is wrong — file bugs with season / date / competition.

**Baseline world:** **Super Test Template** (`templates/super-test.sim`, builtin id `super-test`, seed profile `super-test`). Starts from the eight club leagues, adds Phase 3–5 structure/playoff/GAC labs, and Phase 6 intl (Olympics + U18/U21) on top of eight-league regionals/WBC. Eight League Universe (`eight-league` / `full`) remains the unchanged source profile.

**Calendar phases** (`backend/sim/calendar.py`):

```text
offseason → intl_phase_i → intl_phase_ii → intl_phase_iii
→ preseason_phase_i → preseason_phase_ii → preseason_phase_iii
→ league → postseason_i → postseason_ii → gac
```

Starting season in seed: **2000**. Plan horizon: seasons **2000–2004** (≤5 years).

---

## How to use

1. Skim [super-test-play-guide.md](super-test-play-guide.md) once, then keep §E tick card (or that guide) open.
2. **New Game** → **Super Test Template** (builtin; or Eight League Universe if you prefer the pre-shell name).
3. Pick a favorite club; play normally.
4. At each phase gate below, glance at the listed screens and tick pass/fail.
5. Fail = bug with season, phase, competition, and expected row ID from the matrix.
6. After checklist complete (~5 seasons), optional **Save as Template** if intentional authoring fixes were applied.

**Primary verify surfaces**

| Surface | Route / API |
|---------|-------------|
| Standings + promo/rel zones | League detail / standings |
| League playoffs | Tournament pages for `*P` playoffs |
| GAC berth board | `/gac-qualifiers` · `GET /api/gac/qualifiers/{season}` |
| Intl cups / WBC | Tournament detail + stage advancement |
| Season end moves | Offseason confirm / relegation processing |

---

## A. Coverage inventory (full matrix)

Beyond the user sample list. Each row must have an authored fixture by the end of Phases 2–6 and a written expected outcome here.

**Status legend:** `Baseline` = already true in eight-league · `Author` = Phase 3–6 must add · `Optional` = product supports; include if in scope · `Gap` = deferred / not product-ready

### A1. Pro / reg structure

| ID | Scenario | Template design (how to force) | Expected “pass” | Status | Phase |
|----|----------|--------------------------------|-----------------|--------|-------|
| S-01 | Pro/reg **no divisions** (flat table) | **NORD ↔ NORD2** — single subleague/division named by abbr | Standings, schedule, promo/rel resolve on flat table | Seeded (SIM-389) | 3 |
| S-02 | Pro/reg **division count imbalanced** | **ESL** (2 div) ↔ **ESL2** (3 div: North/Central/South) | Season-end moves land in authored target divisions; zones correct | Seeded (SIM-389) | 3 |
| S-03 | Pro/reg **subleague count imbalanced** | Super Test **NABL** (East+West subleagues) ↔ **NABL2** (1 subleague / 2 div) | Pods/schedule/relegation scoping OK; no orphan subleague refs | Seeded (SIM-389) | 3 |
| S-04 | Pro/reg **balanced control** | **LSAB ↔ LSAB2** — matching 2-division Andes/Amazon | Moves behave as happy-path contrast to S-02/S-03 | Seeded (SIM-389) | 3 |
| S-05 | Promo **top_n** + rel **bottom_n** | All Phase 3 ladders use `top_n` / `bottom_n` pairs | Offseason moves correct teams; history rows recorded | Seeded (SIM-389) | 3 |
| S-06 | Promo/rel **playoff** path | `rule_type=playoff` + attached tournament (field 2/4/8) | Champion promoted; `RelegationPlayoff` recorded | Author | 4 |
| S-07 | Promo/rel **wildcard companion** | NORD2 `top_n` + Include wildcard | Standings zone colors; no automatic move from wildcard alone | Seeded (SIM-389) | 3 |
| S-08 | Division-scoped rules | ESL / ESL2 rules set `from_division` + `to_division` | Only scoped pool feeds the move | Seeded (SIM-389) | 3 |
| S-09 | Eight Top clubs preserved | PBL, TAL, ESL, ABC, BFA, NABL, CCAA, LSAB stay | New Game always starts with these eight | Baseline (shell) | 2 |
| S-10 | Second-tier (reg) leagues exist | NORD2, ESL2, NABL2, LSAB2 (+ NORD flat Top lab) | At least one Top↔Reg link live | Seeded (SIM-389) | 3 |

### A2. League playoff scenarios

| ID | Scenario | Template design | Expected “pass” | Status | Phase |
|----|----------|-----------------|-----------------|--------|-------|
| P-01 | Division winners + wildcards | Super Test: PBL/ABC/CCAA (+ lower NABL2) keep 2 div champs + 2 WC | Brackets seed; champions crown; GAC `tournament_winner` + `league_at_large` fire | Authored | 4 |
| P-02 | Top-N league (no div winners) | **TAL** + flat **NORD** / **NORD2**: league-scope `top_n` 4 | Field size matches; seeding stable | Authored | 4 |
| P-03 | Subleague pods (2 or 4) | **NABL** (2 subleagues East/West): 2 winners + 2 WC → pods of 2 | Contiguous pods; equal invitees per subleague | Authored | 4 |
| P-04 | Avoid divisional matchups | **PBL** / **BFA** keep `avoid_divisional_matchups` | Early rounds respect flag | Baseline (spot-check) | 4 |
| P-05 | Encourage divisional matchups | **ESL** Top + **LSAB2** lower set `encourage_divisional_matchups` | Seeding encourages same-division early | Authored | 4 |
| P-06 | **No playoffs** + table GAC bids | **LSAB** omits postseason; `gac_table_berth` spots=2 (Phase 5 also adds STTL) | `/gac-qualifiers` fills from table | Authored (hand-off 5) | 4+5 |
| P-07 | Best-of series playoff stage | At least one playoff uses `best_of_series` (supported) | Series completes; champion set | Optional | 4 |
| P-08 | Multi-stage league playoff | **NABL** pods → Final 2 (2-stage) | Advancement between stages correct | Authored | 4 |

### A3. GAC berth recipes + backfill

Every kind in `backend/berth_recipes.RECIPE_KINDS` must appear at least once on a path that feeds GAC (or an equivalent club mega-event).

| ID | Recipe / path | How to force | Expected “pass” | Status | Phase |
|----|---------------|--------------|-----------------|--------|-------|
| G-01 | `champion` | **STEC** Super Test Early Cup → GAC (`backend/super_test_gac.py`) | Spot fills with champion; `fill_state=in` | Authored | 5 |
| G-02 | `finalists` | **STLC** Super Test Late Cup → GAC | Champion + runner-up (per spots) | Authored | 5 |
| G-03 | `top_n_stage` | **STPC** Final Four top 2 → GAC | Correct ordered clubs | Authored | 5 |
| G-04 | `league_playoff` + `top_n` mode | **STTNP** lab playoffs → GAC (`top_n=1`) | Spots match field size | Authored | 5 |
| G-05 | `league_playoff` + `division_wildcards` | **STDWP** lab playoffs → GAC | Division winners (+ WC when authored) | Authored | 5 |
| G-06 | `league_table` | **STTL** no-playoffs table berth → GAC | Table places → GAC | Authored | 5 |
| G-07 | `finish_band` | **STPC** group stage places 3–4 → GAC | Only band places fill | Authored | 5 |
| G-08 | `group_winners` | **STPC** group stage → GAC | One per group (per spots) | Authored | 5 |
| G-09 | `group_non_winners` | **STPC** rest-of-groups → GAC | Non-winners only; no double-dip with G-08 | Authored | 5 |
| G-10 | Legacy spot types still used | Eight-league playoffs seed `tournament_winner` + `league_at_large` | Board shows 16-path toward GAC (field widened to 32 on Super Test) | Baseline | 5 (keep) |
| G-11 | `defending_champion` / at-large if UI exposes | Author defending + at-large where product supports | Prior champion retained; at-large fills remainder | Author / verify | 5 |
| G-12 | **Forced chronological backfill** | **STEC** champion + **STLC** finalists share the same 4-club field; `run_forced_backfill_scenario()` | Late winner spot `fill_state=backfilled`; `/gac-qualifiers` shows cascade | Authored | 5 |
| G-13 | Stage 0 qualifying tiebreaker | Force true leftover tie after cascade | Stage 0 appears and resolves | Author (engine covered by unit tests; play force optional) | 5 |
| G-14 | Manual assign override | `PATCH` qualifier `team_id` | Confirmed; chronological repair respects confirmed | Baseline capability | 5 (spot-check) |

### A4. International tournaments — types, stages, windows

Product tournament types (Create Tournament): `international`, `postseason` / `postseason_i`, `league_cup` (+ seed also uses `gac`). **Showcase purged (SIM-348) — not a Super Test target.**

| ID | Event / shape | Type / phase | Stages to verify | Recurrence | Status | Phase |
|----|---------------|--------------|------------------|------------|--------|-------|
| I-01 | Regional cups (EURO, AFRC, WAC, AMRC, PIL, Big Ten, MAC, USAP) | `international` · mostly `intl_phase_ii` | Pool → bracket; EURO pool → play-in → DE bracket; MAC multi-pool | Annual (1) | Authored (baseline shared) | 6 (spot-check) |
| I-02 | WBC | `international` · `intl_phase_iii` | Pool → double-elim; qualifier assembly from regional winners | Every **4** years | Authored (baseline shared) | 6 |
| I-03 | Olympics / all-nations flat | `olympics_spec` · `intl_phase_i` · all-nations entry | Single-elim BO1, random draw | Every **4** years | Authored on Super Test (`OLY`) | 6 |
| I-04 | World Cup | `world_cup_spec` · gated (SIM-11, 256 nations redesign) | Multi-stage when re-enabled | Every **2** years (spec) | Gap | 6 / later |
| I-05 | Youth **U18** | `WorldWide Fight` · `WWF` · `age_band=u18` | Pool → single-elim; roster auto-pick; draft stock | Every **2** years | Authored on Super Test | 6 |
| I-06 | Youth **U21** | `U21 World Cup` · `U21` · `age_band=u21` | Two pools → best-of-series final | Every **2** years | Authored on Super Test | 6 |
| I-07 | Multi-stage pool → play-in → bracket | EURO already | Advancement rules `top_n` / ranks / round winners | Baseline | 6 |
| I-08 | Multi-stage pool → pool → bracket | MAC already | Stage-to-stage group mapping | Baseline | 6 |
| I-09 | `league_cup` club path | STEC / STLC / STPC from SIM-391 GAC matrix | Entrants resolve; stages complete; STPC Group Stage `top_n`×2 → Final Four (SIM-408) | Authored (Phase 5) + SIM-408 | 6 |
| I-10 | Downstream berths intl → WBC | Regional `wbc_qualifiers` winner spots | WBC field fills from champions over cycle | Baseline | 6 |
| I-11 | Stage formats matrix | Cover `pool_play`, `single_elim`, `double_elim`, `best_of_series` across events | Each format sims; `round_robin` **not wired** — do not rely | Baseline + U21 BoS | 6 |
| I-12 | Advancement types | `top_n`, `winner`, `series_winner` (avoid relying on unused `loser` / `wildcard_best_record`) | Teams land in correct next stage/group | Baseline + author | 6 |

### A5. Play-while-test / authoring UX

| ID | Scenario | Expected “pass” | Status | Phase |
|----|----------|-----------------|--------|-------|
| U-01 | Year-by-year checklist usable | This doc §B + [play guide](super-test-play-guide.md) | Shipped | 1+7 |
| U-02 | Logos / names coherent | Reuse eight-league + tournament logos; placeholders OK | Baseline | 2 |
| U-03 | Create wizard tooltip spots listed | Unclear fields feeding Super Test authoring listed; high-priority tips fixed — see **§F** | Shipped (SIM-393) | 7 |
| U-04 | Template enjoyable as primary save | Not a barren harness; eight clubs + cups remain the spine | Design constraint | 2–7 |

### A6. Explicit non-goals (do not invent coverage)

| Item | Why |
|------|-----|
| Showcase / All-Star surfaces | Purged SIM-348 |
| `round_robin` stage format | Placeholder only — not wired |
| Full logo library (SIM-354) | Reuse; note gaps for user assets |
| Pytest-only harness replacing play | Complementary later; not this epic |
| World Cup until SIM-11 redesign | Gated out of seed |

---

## B. Season 1–5 play script (2000–2004)

Assume Super Test authored through Phase 6. Until then, tick **Baseline** rows only and note “blocked on Phase N” for Author rows.

**Convention:** seasons are calendar years. WBC/Olympics fire on years where `(season - first_seed_year) % recurrence == 0` once authored into the world — verify actual recurrence anchors after Phase 6; adjust ticks if first run year differs.

### Shared every season (tick each year)

| Window | Watch | Matrix IDs |
|--------|-------|------------|
| Offseason open | Confirm prior-year promo/rel (after S-05+ live); development ran | S-05–S-08 |
| Intl phases | Regional cups advance stages; berths toward WBC | I-01, I-07, I-08, I-10 |
| Preseason | Any preseason events complete without orphan stages | — |
| League | Standings zones (promo/rel/playoff colors); schedule healthy on flat + imbalanced leagues | S-01–S-04, S-09–S-10 |
| Postseason I | Each lab league’s playoff shape (P-01–P-08 as applicable) | P-* |
| Postseason II / cups | Any club cups scheduled here | I-09 |
| GAC | `/gac-qualifiers` fills; recipe kinds for that year’s sources; note any `backfilled` | G-01–G-14 |
| Offseason close | Moves applied; next season ready | S-05–S-08 |

---

### Season 1 — **2000** · “Smoke the spine”

**Theme:** Prove eight-league baseline + first look at new lab leagues/recipes without waiting for rare cycles.

| # | When | Action | Pass criteria | IDs |
|---|------|--------|---------------|-----|
| 1.1 | New Game | Load Super Test / Eight League; pick a club | Eight Top leagues present; logos resolve | S-09, U-02 |
| 1.2 | Intl I–III | Advance through regional cups | At least one multi-stage cup completes pool→KO; EURO play-in if scheduled | I-01, I-07 |
| 1.3 | League mid | Open flat + imbalanced ladders | Standings render; zones visible if rules authored | S-01–S-04 |
| 1.4 | End league | Note clinching / playoff fields | Invite counts match entry_config | P-01–P-03, P-06 |
| 1.5 | Postseason I | Sim all league playoffs | Champions crowned; avoid-divisional spot-check on PBL/BFA/NABL | P-01, P-04 |
| 1.6 | GAC | Open berth board before/during fill | Baseline winner + at-large paths fill; any new recipes that source from S1 comps fill | G-10, G-* authored for S1 |
| 1.7 | Forced backfill setup | If G-12 authored, confirm conflict sources exist this year **or** note deferred to S2 | Conflict visible on board (pending) | G-12 |
| 1.8 | Offseason | Confirm promo/rel | Moves match zones; no orphan divisions | S-05–S-08 |

**Season 1 exit gate:** Spine playable; any Author rows that must fire annually have evidence or a filed bug.

---

### Season 2 — **2001** · “Recipe matrix + backfill”

**Theme:** Exhaust GAC recipe kinds; force chronological backfill; exercise no-playoffs table bids.

| # | When | Action | Pass criteria | IDs |
|---|------|--------|---------------|-----|
| 2.1 | Intl | Regional cups again | Recurrence cloned; WBC qualifier spots update | I-01, I-10 |
| 2.2 | League | Focus no-playoffs table-bid league + imbalanced reg | Table order stable; zones correct after S1 moves | P-06, S-02–S-03 |
| 2.3 | Postseason | Pod / top-N / encourage-divisional lab leagues | Brackets match design | P-02, P-03, P-05, P-08 |
| 2.4 | GAC | Verify **each** `RECIPE_KINDS` has ≥1 filled spot this year or documented alternate year | G-01–G-09 all evidenced by end of S2 (or S3 if stage sources need another cycle) | G-01–G-09 |
| 2.5 | GAC | Trigger / observe **backfill** | At least one `fill_state=backfilled`; field still complete | G-12 |
| 2.6 | GAC | If leftover true tie | Stage 0 runs | G-13 |
| 2.7 | Offseason | Promo playoff path if authored | Champion promoted; history row | S-06 |

**Season 2 exit gate:** Full recipe set evidenced; backfill path observed once.

---

### Season 3 — **2002** · “Structure stress + youth (optional)”

**Theme:** Re-check imbalanced structure after two years of moves; optional youth events; mid-cycle intl.

| # | When | Action | Pass criteria | IDs |
|---|------|--------|---------------|-----|
| 3.1 | Pre-league | Inspect ladder membership after two promo cycles | No orphan subleague/division refs; team counts coherent | S-02, S-03, S-08 |
| 3.2 | Intl | Multi-pool MAC / USAP paths | Advancement group mapping correct | I-08 |
| 3.3 | Youth (if authored) | U18 and/or U21 window | Rosters age-legal; stages complete; stock modifiers if strong | I-05, I-06 |
| 3.4 | Playoffs / GAC | Spot-check defending champion / at-large if present | Prior GAC champ path behaves | G-11 |
| 3.5 | Formats | Confirm `best_of_series` if authored | Series resolves | P-07, I-11 |

**Season 3 exit gate:** Structure still healthy after churn; optional youth ticked or explicitly deferred.

---

### Season 4 — **2003** · “Regression year”

**Theme:** Quiet year for rare events — use for regression of annual paths and any missed recipe.

| # | When | Action | Pass criteria | IDs |
|---|------|--------|---------------|-----|
| 4.1 | Full season | Play through without authoring changes | Same annual checklist as Shared; no new failures | Shared |
| 4.2 | Gap sweep | Any unticked G-* / P-* / S-* from S1–S3 | Tick or file bug / note Phase gap | All open |
| 4.3 | League cup | If I-09 authored | Completes in its phase | I-09 |
| 4.4 | Tooltips | Note wizard fields that confused play/authoring | Compare against §F; file new spots under SIM-372 | U-03 |

**Season 4 exit gate:** Only rare-cycle (WBC/Olympics/World Cup) and documented Gaps remain.

---

### Season 5 — **2004** · “Quadrennial window”

**Theme:** Rare international cycles (WBC every 4; Olympics every 4 if authored). Aligns with season 2000 + 4.

| # | When | Action | Pass criteria | IDs |
|---|------|--------|---------------|-----|
| 5.1 | Intl I | Olympics / all-nations if in template | Full field; bracket completes | I-03 |
| 5.2 | Intl II | Regionals feed WBC | Qualifier spots confirmed for WBC | I-10 |
| 5.3 | Intl III | **WBC** | Pool → DE bracket; champion crowned | I-02 |
| 5.4 | GAC | Club path still healthy same year as WBC | No national bleed into club GAC board (authoring filter) | G-10, docs note |
| 5.5 | Wrap | Checklist complete; optional Save as Template | All must-have rows pass or have bugs filed | U-01, U-04 |

**If WBC/Olympics first-fire year differs:** retarget 5.1–5.3 to the actual recurrence year within the 5-season window; keep a “rare cycle” season even if it is S2 or S3.

**Season 5 exit gate:** Quadrennial intl verified (or Gap documented); play-while-test complete.

---

## C. Phase feed map (so Phases 2–7 need no re-plan)

| Phase | Ticket | Consumes inventory IDs |
|-------|--------|-------------------------|
| 1 Inventory + checklist | **SIM-387** | U-01 · this document |
| 2 Template shell | SIM-388 | S-09, U-02, U-04 |
| 3 Pro/reg structure lab | SIM-389 | S-01–S-08, S-10 |
| 4 Playoff matrix | SIM-390 | P-01–P-08 |
| 5 GAC recipes + backfill | SIM-391 | G-01–G-14 |
| 6 Intl types/stages | SIM-392 | I-01–I-12 |
| 7 Play guide + tooltips | SIM-393 (+ SIM-372) | U-01 refine, U-03 · play guide + §F |

---

## D. Gaps & follow-ons (explicit)

| Gap | Impact | Disposition |
|-----|--------|-------------|
| Eight-league still has empty `RELEGATION_RULES` | Intentional — labs live on Super Test profile only | SIM-389 shipped labs on `super-test` |
| GAC recipes matrix (SIM-391) | G-01–G-09 + G-12 authored via `backend/super_test_gac.py` on Super Test build/repair | Done (verify in play) |
| STPC Final Four empty / can't advance (SIM-408) | Group Stage lacked `advancement_rules`; empty SE Final Four could ghost-complete; repair filled entries into already-complete stage so calendar could not move forward; mid-session activate skipped matrix repair → `waiting_for_entries` soft-lock | Fixed: `top_n` spots=2 → stage 2; repair re-advances + reopens ghost-complete Final Four and schedules SE games; bracket sim waits for entries instead of ghost-completing; `heal_waiting_bracket_stage` + matrix repair on activate/calendar advance; mid-tournament team edits allowed with warning |
| Stage 0 leftover tie in playthrough | G-13 optional play force; engine covered in `tests/test_berth_backfill.py` | Spot-check |
| Olympics not in eight-league `TOURNAMENT_SPECS` | Intentional — Super Test adds `OLY` only | SIM-392 shipped |
| World Cup gated (SIM-11) | I-04 out until redesign | Gap / later |
| Youth U18/U21 not in eight-league | Intentional — Super Test adds WWF + U21 | SIM-392 shipped |
| `round_robin` | Legacy format; pool engine still runs it, but schema migrates it to `pool_play` and the form authors `pool_play` | Use `pool_play` for new coverage; don't author raw `round_robin` |
| Showcase purged | Do not reintroduce for Super Test | Non-goal |
| Lower-priority wizard tips still thin | Dense but non-blocking labels (CSV paste, Notes, Group name) | Filed under SIM-372 (§F deferred) |
| User logo/name expansions | Placeholders OK | SIM-354 / user supply |

---

## E. Quick tick card (print / side monitor)

```text
Season ____  Club ____________________

[ ] Intl stages OK          [ ] League zones OK
[ ] Playoffs match design   [ ] GAC board complete
[ ] Backfill seen (once)    [ ] Promo/rel moves OK
[ ] Rare intl (if year)     [ ] Bugs filed for fails

Notes:
________________________________________________
```

---

## F. Create wizard tooltip spots (SIM-393 / SIM-372)

Inventory of Create League / Create Tournament controls that were opaque while authoring Super Test coverage. HelpTips use the shared `HelpTip` (`AuthoringKit.jsx`). Longer explainers stay in `HelpPanel` / `HelpCallout`.

### F1. High priority — fixed in SIM-393

| Surface | Field | Why it was unclear | Tip shipped |
|---------|-------|--------------------|-------------|
| Create League · Schedule | Schedule Mode | Mode names (`total_games` / opponent class) not self-explanatory | What each mode controls + which fields matter |
| Create League · Schedule | Total Games / vs Division / Same Subleague / Other Subleague | Easy to fill the wrong mode’s fields | Tip ties each count to its mode |
| Create League · Playoffs | Who advances | Mode labels need the standings rule in plain language | Top-N vs division winners + wildcards |
| Create League · Playoffs | Series length | “Games per bracket round” vs best-of | Best-of length; first to majority |
| Create League · Playoffs | Field size / Wildcard spots | Field must be 2/4/8; wildcards split across subleagues | Spots + bracket-size constraint |
| Create Tournament · Info | Tournament Status | upcoming / active / complete timing | New events usually start upcoming |
| Create Tournament · Info | Logo Path | When blank vs override | Blank auto-resolves from name |
| Create Tournament · Stages | Format | Format IDs vs what sims | Pool / single-elim / double-elim / best-of |
| Create Tournament · Stages | Status / Current Bracket Round | Stage lifecycle vs bracket progress | Upcoming→active→complete; round only for live brackets |
| Create Tournament · Advancement | Advancement Type + From/To Group + Teams Advancing + To Stage | Jargon (`top_n`, `ALL GROUPS`) | Plain language + Super Test examples |
| Create Tournament · Berth recipes | Recipe / Destination / Edition / Playoff shape / Spots / Wild cards / Source * | Recipe kinds opaque; edition this vs next | Concrete “what fills where” tips |

### F2. Deferred to SIM-372 (listed, not blocking Super Test play)

| Surface | Field | Note |
|---------|-------|------|
| Create League · Basic | League Name / Abbreviation | Only “Required” — low confusion once Region tip exists |
| Create League · Structure | Subleague / Division names | Optional-when-single already hinted |
| Create League · CSV | CSV Text | Covered by HelpPanel section layout |
| Create Tournament · Stages | Stage Name / Group N / Notes | Display labels; HelpPanel covers authoring |
| Create Tournament · CSV | CSV Text | Same as league — HelpPanel sufficient |
| Edit Tournament / World Rules / BQ ladder | Remaining dense knobs | Outside Create wizards; SIM-372 rollout. BQ ladder is custom-only after SIM-488 — see [bq-ladder.md](bq-ladder.md) |

### F3. Coordination

- Shared primitive + first rewrite: **SIM-378** (under SIM-372).
- Super Test play does not wait on a full-app tooltip audit — §F1 is enough to author/verify the matrix.
- New opaque fields found during Season 4 (script 4.4) → comment on SIM-372 with surface + field + confusion.

---

## References

- Epic plan: SIM-386 description
- Short play guide: [super-test-play-guide.md](super-test-play-guide.md)
- Eight-league seed: `backend/seed_data.py` (`LEAGUE_SPECS`, `TOURNAMENT_SPECS`, berth helpers)
- Berth recipes: `backend/berth_recipes.py`
- Super Test GAC matrix (SIM-391): `backend/super_test_gac.py` (`apply_super_test_gac_matrix`, `run_forced_backfill_scenario`)
- Backfill: `backend/sim/berth_backfill.py`
- Docs: [create-league.md](create-league.md), [create-tournament.md](create-tournament.md), [promotion-relegation.md](promotion-relegation.md), [qualifiers-and-berths.md](qualifiers-and-berths.md), [postseason-invites.md](postseason-invites.md), [simulation.md](simulation.md)
