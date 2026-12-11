# Free Agency, Offers, and Utility Ranking (SIM-515 / SIM-516)

Free agency has three cooperating pieces:

- The **signing pass** (`backend/sim/free_agency.py`) fills club roster holes by
  position. Clubs with more holes sign first (club id breaks ties). For each
  hole, SIM-516 picks the free agent with the highest **offer utility** for
  that club — not pure overall.
- The **offer model** (`backend/sim/free_agent_offers.py`) records what a club
  is willing to offer a free agent. Missing rows use a deterministic synthetic
  offer derived from league prestige and payroll band.
- **Player preferences** (`backend/sim/free_agent_preferences.py`) supply
  weights, hard nos (absolute vetoes), and soft nos (fixed penalties).

There is no negotiation UI and no signed-contract record beyond the existing
sign transaction payload (offer + utility breakdown for SIM-518). SIM-515 does
ship a **minimal read-only UI**: Free Agents table columns, Player “Club offers”
panel, and Team “Advisory payroll band” panel.

## Offer contract

A `free_agent_offers` row belongs to one club (`team_id`), one unsigned player
(`player_id`), and one market (`season`). A unique constraint on
`(team_id, player_id, season)` means each club has at most one live offer to a
player in a market. Creating another offer for the same key replaces the terms
on that row.

Canonical terms are integer whole dollars:

| Field | Rule |
|-------|------|
| `years` | Integer, 1–8 inclusive |
| `aav` | Integer, $500,000–$40,000,000 inclusive |
| `total_value` | Persisted as `years * aav` |
| `payroll_band` | Snapshot of the club's advisory band key |

The service also accepts `total` instead of `aav` when it divides exactly by
`years`. If both are supplied, `total` must equal `years * aav`.

Targets must be active, unsigned players already in `free_agent` status.
Amateurs, retired/inactive players, signed players, and national teams are
rejected without changing their status.

## Utility ranking (SIM-516)

For each hole, every free agent at that position is scored:

1. Resolve a **normalized offer** (`resolve_offer_for_signing`): persisted row
   if present, else `build_synthetic_offer`.
2. Resolve **geography** (`resolve_geography`) for hometown / location signals.
3. **Hard nos** veto the offer entirely (never signed).
4. Otherwise utility = weighted components (hometown, prestige/10, years fit,
   AAV fit, money fit, location) + small preferred-id bonuses − soft-no
   penalties (0.30 geography, 0.20 prestige/years, 0.25 money; cap 0.75).
5. Pick max utility; ties break by overall desc, then player id asc. No RNG.

If every candidate is vetoed: leave the hole when `allow_generate=False`; use
the existing generated-debut path when True. Weak-club priority is unchanged
(club order by hole count).

Synthetic offer formula: `years = clamp(round(2 + prestige/5), 1, 4)`; AAV is
the band midpoint nudged by prestige within the band, capped by `max_aav`.

AI sign transactions include additive payload fields: `offer`, `utility`,
`vetoes_skipped`, `selected_over_overall`. Commissioner overrides omit those.

## Backend API

Offer create/list and payroll-band lookup are API routes. The frontend only
renders saved offers and advisory bands read-only — it does not create or
negotiate deals.

### Create or replace an offer

```http
POST /api/free-agency/offers
Content-Type: application/json

{
  "team_id": 12,
  "player_id": 345,
  "season": 2094,
  "years": 4,
  "aav": 8000000
}
```

Response (fixed key order; `total` serializes `total_value`):

```json
{
  "id": 7,
  "team_id": 12,
  "player_id": 345,
  "season": 2094,
  "years": 4,
  "aav": 8000000,
  "total": 32000000,
  "payroll_band": "large"
}
```

`season` may be omitted; the API uses the current season. Validation errors
are HTTP 400; unknown teams/players are 404. A total-only body such as
`{"years": 4, "total": 32000000}` is also valid.

### List offers

```http
GET /api/free-agency/offers?season=2094&team_id=12&player_id=345
```

Both filters are optional. Results are sorted by
`(season, team_id, player_id, id)`.

### Advisory payroll band

```http
GET /api/free-agency/payroll-band?team_id=12&season=2094
```

Returns the club's prestige-derived band, league prestige, and `offered_aav`
(the sum of saved offers for that club/season). It does not reject offers,
subtract money, or represent actual payroll.

Free-agent rows from `GET /api/players/free-agents` also include a read-only
`fa_offers` array for the returned page. `GET /api/players/{id}` exposes the
same `fa_offers` list when the player is a free agent.

### In-app read-only surfaces (UAT)

| Surface | What to look for |
|---------|------------------|
| `/players/free-agents` | **Name** filter + **Offers** count + **Top offer** (years · AAV) columns |
| `/players/{id}` (FA) | **Club offers** panel with years / AAV / total / band |
| `/teams/{id}` (club) | **Advisory payroll band** (prestige, range, max AAV, offered AAV) |

## Placeholder payroll bands

These bands derive from existing `League.prestige` (1–10, default 5). They are
advisory; `max_aav` is the synthetic-offer ceiling and `offered_aav` is the
budget hook for later tuning.

| Band | League prestige | Min–max annual payroll | Max AAV per offer |
|------|-----------------|------------------------|-------------------|
| `small` | 1–3 | $0M–$50M | $10M |
| `middle` | 4–6 | $25M–$100M | $15M |
| `large` | 7–8 | $100M–$300M | $30M |
| `elite` | 9–10 | $200M–$1B | $50M |

The values are constants in `PAYROLL_BANDS`; tuning them does not require a
schema change.

## Persistence and old saves

`Base.metadata.create_all` creates the table for new saves. Generic ORM schema
sync creates it for old saves, and `ensure_free_agent_offer_indexes()` adds the
standalone indexes idempotently. The same path runs during parallel-day
snapshot repair, so no separate `parallel_day.py` change is needed.

## Service surface

- `create_or_replace_offer(...)`
- `get_offer(...)`
- `list_offers_for_season(...)`
- `list_offers_for_player(...)`
- `payroll_context_for_team(...)`
- `offer_to_dict(...)`
- `build_synthetic_offer(...)` / `resolve_offer_for_signing(...)`
- `score_offer_utility(...)` / `resolve_geography(...)` (preferences module)
- `select_free_agent_for_hole(...)` / `take_free_agent_for_hole(...)`

Focused coverage lives in `tests/test_free_agent_offers.py` and
`tests/test_free_agency_utility.py`.
