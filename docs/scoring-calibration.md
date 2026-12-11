# League scoring calibration

This is the map for understanding and measuring league run environments. The game uses one shared plate-appearance engine; there are no separate MLB/NPB scoring-rate presets today. League flavor comes from the shared rates interacting with player talent, parks, and on-field rules.

## Scoring layers

| Layer | Where it lives | What it changes |
|---|---|---|
| Plate-appearance outcomes | [`backend/sim/engine.py`](../backend/sim/engine.py) — `resolve_pa`, `BASE_WALK_RATE`, `BASE_STRIKEOUT_RATE`, `BASE_XBH_RATE` | Shared walk, hit-by-pitch, strikeout, out, hit, and extra-base-hit probabilities |
| Simulation realism | [`backend/sim/realism.py`](../backend/sim/realism.py) — `platoon_pa_modifiers`, `catcher_framing_modifiers` | Batter/pitcher handedness and catcher glove adjust the shared walk, strikeout, and contact chain |
| Park and venue | [`backend/ballpark.py`](../backend/ballpark.py) — `ParkFactors`, `altitude_outcome_scales`, `resolve_game_park_factors`; [`backend/team_ballpark.py`](../backend/team_ballpark.py) — `PARK_FACTOR_DOCS` | Per-game outcome modifiers from park factors, handedness splits, fence geometry, and altitude |
| Player talent | [`backend/nation_quality.py`](../backend/nation_quality.py) — `max_pot_for_nation`; [`backend/skill_draw.py`](../backend/skill_draw.py) — `scaled_skill_draw`; [`backend/seed.py`](../backend/seed.py) | The nation/region talent pool influences player skill ratings, which feed the same shared outcome engine |
| On-field rules | [`backend/rule_pack.py`](../backend/rule_pack.py) — `RulePack`, `PRESETS`, `resolve_rule_pack` | Game structure and rules such as innings, DH, extra-inning runners, mercy rules, and roster/count settings—not the shared batting-rate baselines |

## Shared plate-appearance engine

`resolve_pa` processes outcomes in sequence. The baseline rates and clamps are in `backend/sim/engine.py`:

| Outcome step | Baseline and adjustments | Clamp / behavior |
|---|---|---|
| Walk | `BASE_WALK_RATE = 0.078`, scaled by batter eye (`eye / 50`), pitcher control (`50 / control`), platoon, and catcher framing | 0.012–0.22 |
| Hit by pitch | Flat probability `0.008` after the walk check fails | Separate outcome; not part of the walk baseline |
| Strikeout | `BASE_STRIKEOUT_RATE = 0.275`, scaled by pitcher stuff (`stuff / 50`), batter contact (`50 / contact`), platoon, and catcher framing | 0.06–0.48 |
| Ball in play | Team defense determines whether a ball in play becomes an out before the hit checks | Defense is not a league scoring preset |
| Extra-base hit | `BASE_XBH_RATE = 0.200`, scaled by batter power, pitcher velocity, park HR factor, contact, and pull-side geometry | 0.025–0.30; successful outcomes are partitioned into HR, triple, or double using park-weighted shares |
| Single | Contact and park single/contact factors determine the single branch after the extra-base-hit check (BIP single multiplier `1.00`) | Bounded contact/single probability |

The skill ratios use a 50-point reference (`eye/50`, `stuff/50`, `power/50`, `50/control`, and `50/velocity`). The XBH gate and the HR/triple/double partition are separate steps: park factors alter the outcome mix, and the partition shares sum to one.

## Parks and altitude

Park factors are indexed to **100 = league average**. A value above 100 favors hitters for that outcome; a value below 100 suppresses it. The simulation also supports left/right batter splits and a mild pull-side fence-geometry modifier. A missing or neutral park uses factors of 100.

Altitude is applied on top of the park outcome factors. `backend.park_adjustment.altitude_index` treats sea level as 100, adds one index point per 200 feet, and clamps the index to 70–140. In the simulation, altitude applies the full change to home runs, 55% of it to doubles/triples, and 35% to singles/contact.

Do not confuse those in-game effects with `backend/park_adjustment.py`'s display-only park scalar. That scalar estimates a 50/50 home/neutral-road environment for rate stats shown in leaderboards and career/team tables. It does not change `resolve_pa`; counting stats remain raw.

## Talent and rule packs

`scaled_skill_draw` scales a player's skill draw to the nation's `max_pot`; nation quality and the available nation/region pool therefore affect scoring indirectly through the skills of players on the field. This is not a separate set of league batting rates. When observed league lines differ, check the talent mix as well as the engine and parks before retuning a baseline.

Rule packs in `backend/rule_pack.py` control on-field rules—for example regulation innings, designated hitter use, extra-inning runners, and mercy rules. Presets such as `mlb_2024`, `amateur_7_mercy`, and `wbc_extras` do not define separate walk, strikeout, or hit rates. All leagues use the shared `resolve_pa` engine.

## SIM-333 acceptance band and measurement

`backend/benchmark.py` defines `LEAGUE_LINE_BANDS` and the `league_lines` preset. The band is for one generated DH league over a 162-game schedule:

| Measure | Target band |
|---|---:|
| Runs per team-game (R/G) | 4.1–5.0 |
| Batting average (BA) | .240–.260 |
| On-base percentage (OBP) | .305–.330 |
| Slugging percentage (SLG) | .390–.430 |
| Home runs per nine innings (HR/9) | 0.95–1.40 |
| Strikeout rate (K%) | 20–25% |
| Walk rate (BB%) | 7.5–10.0% |
| Earned run average (ERA) | 3.90–4.70 |

Run the dedicated calibration sample from the repository root:

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --preset league_lines
```

The preset creates a temporary simulation database, uses normal talent draws and seeded parks, simulates the calibration league, and prints its measured lines beside the band. It is intentionally excluded from the default speed suite and its 30-game SIM-41 world. SIM-333 established this band. SIM-469 re-measured a hot environment and applied a minimal shared-engine cool-down (`BASE_WALK_RATE` 0.080→0.078, `BASE_STRIKEOUT_RATE` 0.255→0.275, `BASE_XBH_RATE` 0.230→0.200, BIP single multiplier 1.05→1.00); the band itself is unchanged.
