# API Reference

Key REST endpoints for **FULL COUNT** (repo/package still named ootp-style baseball simulator until SIM-491). Full interactive docs: http://127.0.0.1:8000/docs

Base URL (dev): `http://127.0.0.1:8000`

---

## Health

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Liveness + diagnostics: `{ "status": "ok", "pid", "uptime_sec", "last_request", "interactive_sim", "sim_job", "worker_hint", "probed_at" }` (SIM-463). Also writes `logs/dev-last-activity.json`. |

---

## World saves & templates

Prefix: `/api/world` — file-based `.sim` SQLite worlds under `saves/` and `templates/`.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/world/status` | Active world, dirty flag, continue path |
| GET | `/api/world/saves` | List managed saves |
| GET | `/api/world/templates` | Built-in + user templates |
| POST | `/api/world/save` | Checkpoint / save-as (`{ name? }`) |
| POST | `/api/world/save-as-template` | Copy active world to templates |
| POST | `/api/world/new` | New save from template |
| POST | `/api/world/load` | Load save or template→new save |
| POST | `/api/world/continue` | Re-activate last pointer |
| POST | `/api/world/delete` | Delete user save/template (builtins protected) |
| POST | `/api/world/rename` | Rename user save/template |
| POST | `/api/world/import` | Multipart `.sim`/zip import; optional load |
| GET | `/api/world/export?path=` | Download a managed `.sim` |

Year-end: after season rollover commits, the active `.sim` is overwritten in place (quicksave).

---

## Season state

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/season/state` | Current season, phase, phase_day, paused_for_review |

Response example:

```json
{
  "season": 2000,
  "current_phase": "league",
  "phase_day": 42,
  "paused_for_review": false
}
```

---

## Leagues

Prefix: `/api/leagues`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/leagues` | List all leagues |
| GET | `/api/leagues/{id}` | League detail + teams + schedule_config |
| GET | `/api/leagues/{id}/hub` | Composite League Detail payload (standings, stats, schedule preview, divisions, rules) |
| GET | `/api/leagues/{id}/standings` | Standings with qualification zones (used for `— X` / `— WC` / `— P` / `— R` suffixes) |
| GET | `/api/leagues/{id}/schedule` | Full schedule; `?preview=true` for recent/upcoming |
| GET | `/api/leagues/{id}/stats` | Top 10 batting/pitching |
| GET | `/api/leagues/{id}/relegation-rules` | Relegation rules from this league |
| GET | `/api/leagues/{id}/divisions` | Subleagues and divisions |
| POST | `/api/leagues` | Create league (JSON body); schedule generated when ≥2 teams |
| POST | `/api/leagues/import-csv` | Create from CSV — `{ "csv_text": "..." }` |
| PATCH | `/api/leagues/{id}` | Update league metadata / rules (relegation arrays replace from-league rules) |

---

## Teams

Prefix: `/api/teams`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/teams` | All teams (includes rebuilt W-L records) |
| GET | `/api/teams/picker` | Lightweight identity/branding list for dropdowns (`?include_national=true`) |
| GET | `/api/teams/{id}` | Team detail |
| GET | `/api/teams/{id}/roster` | Players + skills |
| GET | `/api/teams/{id}/stats` | Team batting/pitching leaders |
| GET | `/api/teams/{id}/history` | Season history |
| PATCH | `/api/teams/{id}` | Edit team profile / identity |
| PATCH | `/api/teams/{id}/roster/{player_id}` | Roster status/role maintenance |

---

## Players

Prefix: `/api/players`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/players/{id}` | Player profile |
| GET | `/api/players/{id}/stats` | Season stats history |
| PATCH | `/api/players/{id}` | Edit player profile |
| PATCH | `/api/players/{id}/skills` | Edit player skills |

---

## Standings (global)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/standings` | All teams; `?league={id}` for one league |

---

## Leaderboards

| Method | Path | Query params | Description |
|--------|------|--------------|-------------|
| GET | `/api/leaderboards/batting` | `stat`, `league`, `position`, `min_pa`, `limit` | Batting leaders |
| GET | `/api/leaderboards/pitching` | `stat`, `league`, `position`, `min_ip`, `limit` | Pitching leaders |

### Batting `stat` values

`ops_plus`, `woba`, `avg`, `obp`, `slg`, `pa`, `hits`, `hr`, `runs`, `rbi`

Default: `ops_plus`. Default `min_pa`: 1. Default `limit`: 500.

### Pitching `stat` values

`era_plus`, `fip_minus`, `era`, `fip`, `whip`, `k9`, `bb9`, `ra`, `ip`, `so`

Default: `era_plus`. UI uses `min_ip=5`. Lower-is-better stats sort ascending in UI.

### Batting response fields

`player_id`, `player_name`, `team_id`, `team`, `team_abbreviation`, `position`, `pa`, `ab`, `avg`, `obp`, `slg`, `woba`, `hits`, `hr`, `runs`, `rbi`, `bb`, `so`, `sb`, `ops`, `ops_plus`, `games`

### Pitching response fields

`player_id`, `player_name`, `team_id`, `team`, `position`, `games`, `gs`, `ip`, `ra`, `k9`, `bb9`, `era`, `whip`, `fip`, `era_plus`, `fip_minus`, `so`, `bb`, `h`, `er`, `runs_allowed`, `hr_allowed`, `w`, `l`, `sv`

---

## Tournaments

Prefix: `/api/tournaments`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/tournaments` | List tournaments |
| GET | `/api/tournaments/{id}` | Detail + stages |
| GET | `/api/tournaments/{id}/stages/{n}` | Stage payload |
| GET | `/api/tournaments/{id}/stages/{n}/groups/{gid}` | Group payload |
| GET | `/api/tournaments/{id}/qualifiers` | **Outbound** downstream berths |
| GET | `/api/tournaments/{id}/inbound-qualifiers` | Berths feeding this tournament |
| POST | `/api/tournaments` | Create tournament |
| POST | `/api/tournaments/import-csv` | CSV import |
| POST | `/api/tournaments/{id}/sim-stage` | Sim next incomplete stage |
| PATCH | `/api/tournaments/{id}` | Update tournament metadata / setup |
| PATCH | `/api/tournaments/{id}/qualifiers/{spot_id}` | Assign team — `{ "team_id": N }` |
| PUT | `/api/tournaments/{id}/youth-rosters/{team_id}` | Replace U18/U21 roster picks for a nation |
| DELETE | `/api/tournaments/{id}` | Delete one tournament + cascaded data |
| DELETE | `/api/tournaments/bulk` | Bulk delete |

### Delete tournament

**Single:**

```http
DELETE /api/tournaments/5
```

Response: `{ "success": true, "deleted_id": 5 }`

**Bulk:**

```http
DELETE /api/tournaments/bulk
Content-Type: application/json

{ "ids": [3, 4, 5] }
```

Or keep by name:

```json
{ "keep_names": ["World Baseball Classic", "Global Assembly of Champions"] }
```

Deletes: advancement rules, qualifier spots (as source), tournament games, linked games, box scores, game logs.

---

## GAC / Qualifiers

Prefix: `/api/gac`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/gac/qualifiers/{season}` | Qualifier spots for season; optional `?target_tournament_id=` |
| PATCH | `/api/gac/qualifiers/{spot_id}` | Manual assign — `{ "team_id": N }` |

When `target_tournament_id` omitted, API auto-selects tournament with `phase=gac` for that season.

---

## Simulation

Prefix: `/api/sim`

| Method | Path | Body | Description |
|--------|------|------|-------------|
| POST | `/api/sim/next-event` | — | One event (synchronous) |
| POST | `/api/sim/next-day` | — | One league day (synchronous) |
| POST | `/api/sim/next-bracket-round` | — | Bracket helper |
| POST | `/api/sim/advance-days` | `{ "days": 30 }` | Bulk events — **async job** by default; `{ "sync": true }` for tests |
| POST | `/api/sim/to-season-milestone` | `{ "milestone": "midseason" }` | Bulk to milestone — async by default |
| POST | `/api/sim/to-date` | `{ "target_date": "2000-06-15" }` | Bulk to date — async by default |
| POST | `/api/sim/full-season` | — | Remainder of league phase — async by default |
| POST | `/api/sim/offseason-confirm` | optional `{ "division_assignments": [...] }` | Offseason Confirm — **async job** by default; `{ "sync": true }` for tests |
| POST | `/api/sim/jobs` | `{ "job_type": "milestone", ... }` | Explicit background job enqueue |
| GET | `/api/sim/jobs/active` | — | Active queued/running job or null |
| GET | `/api/sim/jobs/{id}` | — | Job status / progress |
| POST | `/api/sim/jobs/{id}/cancel` | — | Request cancellation |
| POST | `/api/sim/process-season-end` | `{ "season": 2000 }` | Relegation + history (offseason only) |
| POST | `/api/sim/reset-world` | `?confirm_discard=true` when dirty | Re-seed active `.sim` from source template (destructive) |

Bulk endpoints return `{ "async": true, "job": {...} }` unless `sync=true` or `OOTP_SIM_SYNC=1`. Only one active job is allowed; a second enqueue returns HTTP 409.

---

## Calendar & results

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/calendar/{season}` | Phase windows for season |
| GET | `/api/results/latest` | Latest SimulationResult |

---

## Games

Prefix: `/api/games`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/games/{id}` | Game detail + box score |

---

## Relegation

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/relegation-playoffs` | Relegation playoff rows (WIP) |

---

## Static assets

| Method | Path | Description |
|--------|------|-------------|
| GET | `/static/logos/teams/{file}.png` | Team logos |
| GET | `/static/logos/leagues/{file}.png` | League logos |
| GET | `/static/logos/tournaments/{file}.png` | Tournament logos |
| GET | `/static/logos/nations/{file}.png` | National-team logos |
| GET | `/static/logos/trophies/{file}.png` | Trophy-case art (slug-named; resolved by `backend/team_profile.py`) |

---

## Example requests

### Create league

```bash
curl -X POST http://127.0.0.1:8000/api/leagues \
  -H "Content-Type: application/json" \
  -d '{"name":"Test League","abbreviation":"TL","region":"Pacific","type":"major","uses_dh":true,"schedule":{"config_type":"total_games","total_games":100},"subleagues":[{"name":"Main","divisions":[{"name":"Main"}]}],"teams":[{"name":"Test","nick_name":"Club","abbreviation":"TST","country":"USA","subleague":"Main","division":"Main"}]}'
```

### Create tournament

```bash
curl -X POST http://127.0.0.1:8000/api/tournaments \
  -H "Content-Type: application/json" \
  -d '{"name":"Cup","type":"international","season":2000,"phase":"preseason","stages":[{"name":"Final","format":"single_elim","config":{"team_count":4,"seeded":true}}]}'
```

### Bulk sim 10 days

```bash
curl -X POST http://127.0.0.1:8000/api/sim/advance-days \
  -H "Content-Type: application/json" \
  -d '{"days":10}'
```

### Delete all tournaments except WBC and GAC

```bash
curl -X DELETE http://127.0.0.1:8000/api/tournaments/bulk \
  -H "Content-Type: application/json" \
  -d '{"keep_names":["World Baseball Classic","Global Assembly of Champions"]}'
```

---

## Error responses

FastAPI returns `{ "detail": "message" }` with 4xx/5xx status.

Common authoring errors:

- `400` — validation (missing league_id for postseason, bad CSV)
- `404` — entity not found

---

## Related docs

- [create-league.md](create-league.md) — league payloads
- [create-tournament.md](create-tournament.md) — tournament payloads
- [simulation.md](simulation.md) — sim endpoints in depth
- [dev-setup.md](dev-setup.md) — running the API
- [bq-ladder.md](bq-ladder.md) — BQ custom milestone ladder (world settings API)
- [promotion-relegation.md](promotion-relegation.md) — `start_season`, zones, and P/R suffixes
