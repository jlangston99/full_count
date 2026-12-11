# BQ milestone ladder

Commissioner-authored nation baseball-quality milestones, stored on the active `.sim` world (`WorldMeta.bq_ladder`) and applied during the offseason BQ auto-adjust.

**Current behavior (SIM-488): custom rows only.** There is no premade built-in milestone pack. A new or empty ladder has no premade rows. Adding, editing, disabling, or deleting a custom milestone affects only that row. Custom rows are stored in the ladder document's `_extra` array.

The BQ model intentionally has a stable identity: max climb and neighbor leak handle incremental growth, while authored milestones grant the highest earned rung.

> Legacy saves may still contain `_use_builtins`, `_disabled`, or bare builtin milestone ids. The current resolver ignores those as ladder sources; only commissioner-authored `_extra` rows are evaluated. Existing saves are not migrated into a replacement premade pack.

---

## Where to edit

**World Rules → BQ growth → Custom milestones** (`frontend/src/pages/WorldRules.jsx`, `frontend/src/components/BqSpreadSetting.jsx`).

API: `PATCH /api/world/settings` with a `bq_ladder` patch. World status exposes the rows and recipe catalog through `GET /api/world/status`:

| Field | Meaning |
|-------|---------|
| `bq_ladder` | Current custom rows: `key`, `label`, `kind`, `params`, `rung`, `enabled` |
| `bq_ladder_kinds` | Recipe presets available to the Add control |
| `bq_use_builtins` | Legacy compatibility field; the premade pack is gone, so do not treat it as an authoring option |
| `bq_growth` | Separate growth knobs (max climb, neighbor leak, leak trigger, …) |

---

## Ladder semantics

- Rungs are **0–6**. Rung 0 grants nothing.
- A nation takes the **highest** rung whose row is enabled and whose recipe is met; lower rungs are not prerequisite steps.
- Disabling a row (`enabled: false`) keeps it in the ladder but prevents it granting a rung.
- `compound` rows (SIM-487) combine at least two commissioner-authored conditions with **any** or **N of M**.
- Neighbor leak is a growth knob, not a milestone row.
- The offseason report still requires confirmation before BQ is written.

### Example patch

Add one custom Elo milestone at rung 4, then turn that same row off / remove it by its returned `key`:

```json
{ "bq_ladder": { "add": { "kind": "elo", "rating": 1800, "rung": 4 } } }
```

```json
{ "bq_ladder": { "extra_abc123": { "enabled": false } } }
```

```json
{ "bq_ladder": { "remove": "extra_abc123" } }
```

Row ids are generated (`extra_…`); use the `key` returned by `GET /api/world/status` rather than guessing one.

---

## Implementation map

| Concern | Source |
|---------|--------|
| Resolve custom rows (`_extra` only) | `backend/bq_auto_adjust.py` → `resolve_rows`, `ladder_field_rows`, `empty_world_ladder` |
| Apply add/remove/rung/enable patches | `backend/bq_auto_adjust.py` → `update_bq_ladder` |
| Highest-rung evaluation | `backend/bq_auto_adjust.py` → `eligible_level_from_facts` |
| Recipe presets + parameter validation | `backend/bq_recipes.py` → `RECIPE_PRESETS`, `params_for_add`, `ladder_kind_catalog` |
| World status / settings API | `backend/world_io.py`, `backend/routers/world.py` |

Related: [simulation.md](simulation.md) (offseason), [seed-data.md](seed-data.md) (starting nation quality).