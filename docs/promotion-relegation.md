# Promotion and Relegation

How leagues link across tiers via `RelegationRule` rows, Create/Edit League UI, CSV section 4, standings zones, and season-end processing.

---

## Implementation status

| Feature | Status |
|---------|--------|
| `RelegationRule` model + API read | Implemented |
| CSV section 4 on league import | Implemented |
| JSON `relegation_rules` on `POST /api/leagues` | Implemented |
| Create League form UI (Promo / Rel) | Implemented |
| Entity Edit rule authoring | Implemented (`PATCH` with `relegation_rules`) |
| Optional wildcard companion on a rule | Implemented (default off) |
| Playoff rule + create/attach tournament | Implemented |
| `seed_data.RELEGATION_RULES` | Empty on eight-league / `full`; **Super Test** seeds Phase 3 ladders (`SUPER_TEST_RELEGATION_RULES`) |
| `bottom_n` / `top_n` season-end moves | Implemented |
| `playoff` season-end (tournament champion → destination) | Implemented when `tournament_id` set |
| `wildcard` zone coloring | Implemented (standings UI) |
| `manual` rule type | Reserved (standings only) |
| `start_season` deferral (zones + season-end + suffixes) | Implemented (SIM-453 / SIM-476) |
| First season + reciprocal authoring UI | Implemented |
| `— P` / `— R` standings suffixes in team color | Implemented (SIM-476); combine with `— X` / `— WC` |
| `RelegationPlayoff` model | List API + season-end rows for completed playoff paths |

---

## Rule model

`RelegationRule` fields:

| Field | Meaning |
|-------|---------|
| `from_league_id` | Source league |
| `from_division_id` | Optional — scope to one division |
| `to_league_id` | Destination league |
| `to_division_id` | Optional — destination division |
| `spots` | Number of teams |
| `rule_type` | `bottom_n`, `top_n`, `playoff`, `wildcard`, `manual` |
| `tournament_id` | Optional — linked relegation playoff tournament (`playoff` only) |
| `start_season` | Optional — first season year zones + moves apply; `null` = active immediately |

---

## Rule types

### `bottom_n` — relegation

Selects the **bottom** `spots` teams from scoped standings. At season end teams move to `to_league_id` / `to_division_id` (`movement` = `relegated`).

### `top_n` — promotion

Selects the **top** `spots` teams. Movement = `promoted`.

### `playoff` — tournament decides

Standings zone for positions **1..spots**. At season end:

- No `tournament_id` → warning (create/attach a tournament on Create or Edit League).
- With tournament + champion for that season → champion is **promoted** to `to_league_id`; a `RelegationPlayoff` row is recorded.

Authoring options:

- **Create tournament** — builds a recurring Postseason I club tournament seeded from playoff spots (+ optional wildcard spots). Field size must be 2, 4, or 8.
- **Attach tournament** — set `tournament_id` to an existing tournament (or use Create Tournament, then attach).

### `wildcard` — optional companion

Colors the zone after direct playoff/top spots. Created automatically when **Include wildcard** is enabled on a primary rule (default **off**). Does not move teams by itself.

### `manual` — reserved

Skipped in zone building and season-end processing.

---

## Create / Edit UI

**Create League → Promo / Rel** and **Edit League → Promotion / Relegation**:

- Rule type: bottom N / top N / playoff
- Spots, target league (must already exist), optional division scope
- **First season** (`start_season`) — blank = active immediately; set e.g. `2004` so zones and club moves begin with that season’s results
- Optional wildcard (default off)
- Optional standings **tiebreakers** ladder (default: W-L then name)
- Top N only: optional **Also create reciprocal relegation** (default off) — creates matching `bottom_n` on the target league with the same spots + `start_season`
- Playoff: create tournament or attach existing
- Standings names use em-dash suffixes, not hyphenated `-P` / `-R`: `Name— P`, `Name— R`. Multiple marks combine (for example `Name— X— P`), use the club's team color, and appear on `/standings`, league hubs / Home, the season-end yearbook, and History. The legend includes **— P** and **— R** beside **— X** / **— WC**. These suffixes come from the same active qualification zones as the standings colors and stay hidden before `start_season`.

Saving Edit League **replaces** all `from_league` rules for that league (reciprocal rows live on the target league and are reused/updated, not wiped by this replace).

League Detail shows a read-only rules list with edit link. Deferred rules show **starts YYYY** when `start_season` is set.

When a destination league has exactly one division, rules auto-bind that division even if the form still says `Main`. Multi-division destinations need an explicit target division name (or commissioner assignment after the move).

---

## JSON API (`relegation_rules`)

Include in `POST /api/leagues` or `PATCH /api/leagues/{id}`:

```json
"relegation_rules": [
  {
    "from_subleague": "Main",
    "from_division": "East",
    "to_league_name": "Pacific Baseball League 2",
    "to_subleague": "Main",
    "to_division": "Main",
    "spots": 2,
    "rule_type": "bottom_n",
    "league_scope": false,
    "include_wildcard": false
  },
  {
    "rule_type": "playoff",
    "spots": 2,
    "to_league_name": "European Super League",
    "to_subleague": "Main",
    "to_division": "Main",
    "league_scope": true,
    "create_tournament": true,
    "series_length": 5,
    "include_wildcard": true,
    "wildcard_spots": 2
  },
  {
    "rule_type": "top_n",
    "spots": 3,
    "to_league_name": "American League",
    "to_subleague": "Main",
    "to_division": "Main",
    "league_scope": true,
    "start_season": 2004,
    "create_reciprocal": true
  }
]
```

`start_season` omitted or null = rule is active for every season. `create_reciprocal: true` on `top_n` ensures a matching `bottom_n` exists on the target league (same spots + `start_season`).

Attach instead of create: `"tournament_id": 42` (and omit `create_tournament`).

---

## CSV section 4 (league import)

Still supported — see [create-league.md](create-league.md).

---

## Season-end processing

`POST /api/sim/process-season-end` / offseason hook → `process_season_end(season, db)`:

1. Archives `TeamSeasonHistory`
2. Ranks clubs from that season’s **finalized regular games** (not wiped live `Team.wins`)
3. Skips any rule whose `start_season` is set and `season < start_season` (standings zones also stay inactive until then)
4. Applies `bottom_n` / `top_n` moves (authored tiebreakers when set)
5. For `playoff` with tournament champion → promote champion; else warn
6. Skips bare `wildcard` / `manual`
7. Prefers authored `to_division_id`; if missing and the destination has one division, uses it

Standings **— P** / **— R** suffixes are a live display of the same zone qualifications (and frozen `movement` on yearbook/history rows), not an extra movement rule. They do not promote or relegate anyone by themselves.

### Offseason checklist — assign divisions during the move

The offseason movement report lists clubs that will land without a division **before** confirm (pending promo/rel plus any current orphans). Commissioners pick a destination division on that panel; Confirm sends `division_assignments` with the apply step so clubs are bound during the move — not a year later after schedules have already been built without them.

---

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/leagues/{id}/relegation-rules` | Rules from this league (includes `tournament_id` / name) |
| PATCH | `/api/leagues/{id}` | May include `relegation_rules` (replace) |
| GET | `/api/relegation-playoffs` | Playoff rows |
| POST | `/api/sim/process-season-end` | Apply promotion/relegation |

---

## Related

- [create-league.md](create-league.md) — form + CSV section 4
- [postseason-invites.md](postseason-invites.md) — league playoff entry configs
- [create-tournament.md](create-tournament.md) — tournament type / League Entrants authoring
