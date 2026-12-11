"""Shared test fixture: author the former premade BQ ladder as custom rows.

SIM-488 removed built-in milestone packs. Tests that need the old canonical
ladder use this helper to seed commissioner-authored ``_extra`` rows.
"""

from __future__ import annotations

from backend.models import WorldMeta


def _event_params(
    *,
    result: str = "place",
    place: int,
    times: int = 1,
    field_min: int | None = None,
    prestige_min: int | None = None,
    prestige_max: int | None = None,
    age_band: str = "senior",
    team_source: str,
    family: bool = False,
) -> dict:
    params = {
        "result": result,
        "place": place,
        "times": times,
        "age_band": age_band,
        "team_source": team_source,
        "family": family,
    }
    if field_min is not None:
        params["field_min"] = field_min
    if prestige_min is not None:
        params["prestige_min"] = prestige_min
    if prestige_max is not None:
        params["prestige_max"] = prestige_max
    return params


def _extra_row(
    row_id: str,
    *,
    kind: str,
    params: dict,
    rung: int,
    label: str | None = None,
    elo_band: int = 0,
) -> dict:
    row = {
        "id": row_id,
        "kind": kind,
        "params": params,
        "threshold": params.get("count") or params.get("rating") or 1,
        "rung": rung,
        "enabled": True,
    }
    if label:
        row["label"] = label
    if elo_band:
        row["elo_band"] = elo_band
    return row


def canonical_custom_rows() -> list[dict]:
    """Old premade ladder semantics, represented as custom ``_extra`` rows.

    ``elo_band`` is kept on the row exactly as the old builtin specs had it.
    """
    rows: list[dict] = []
    for row_id, count, rung in (
        ("clubs_1", 1, 1),
        ("clubs_2", 2, 2),
        ("clubs_8", 8, 3),
    ):
        rows.append(
            _extra_row(
                f"extra_{row_id}",
                kind="clubs",
                params={"count": count},
                rung=rung,
                label=f"{count} club" + ("" if count == 1 else "s"),
            )
        )
    for base, base_label, rung, event_kwargs in (
        ("large_field_top4", "Top 4 in a field of 8+", 1, {"place": 4, "field_min": 8}),
        ("large_field_win", "Win in a field of 8+", 2, {"place": 1, "field_min": 8}),
        ("prestige_8_9_top4", "Top 4 at prestige 8–9", 3, {"place": 4, "prestige_min": 8, "prestige_max": 9}),
        ("prestige_8_9_win", "Win at prestige 8–9", 4, {"place": 1, "prestige_min": 8, "prestige_max": 9}),
        ("prestige_10_top4", "Top 4 at prestige ≥ 10 (3 times)", 5, {"place": 4, "times": 3, "prestige_min": 10}),
        ("prestige_10_win", "Win at prestige ≥ 10 (2 times)", 6, {"place": 1, "times": 2, "prestige_min": 10}),
    ):
        for team_source, prefix in (("nt", "NT"), ("club", "Club")):
            rows.append(
                _extra_row(
                    f"extra_{base}_{team_source}",
                    kind="event_result",
                    params=_event_params(team_source=team_source, **event_kwargs),
                    rung=rung,
                    label=f"{prefix}: {base_label}",
                )
            )
    rows.append(
        _extra_row(
            "extra_world_cup_quarterfinal",
            kind="event_result",
            params=_event_params(
                result="last",
                place=8,
                times=1,
                prestige_min=10,
                age_band="open",
                team_source="nt",
            ),
            rung=3,
            label="Reach last 8 at prestige ≥ 10",
        )
    )
    for elo_band, rating in enumerate((1600, 1700, 1800, 1900, 2000, 2100), start=1):
        rows.append(
            _extra_row(
                f"extra_elo_{rating}",
                kind="elo",
                params={"rating": rating},
                rung=elo_band,
                label=f"National-team Elo {rating}",
                elo_band=elo_band,
            )
        )
    rows.append(
        _extra_row(
            "extra_intl_win",
            kind="intl_wins",
            params={"wins": 1, "opponent_elo_min": None, "prestige_min": None},
            rung=2,
            label="International win",
        )
    )
    rows.append(
        _extra_row(
            "extra_found_league",
            kind="found_league",
            params={"min_clubs": 1, "prestige_min": 1},
            rung=4,
            label="Found a professional league",
        )
    )
    return rows


def author_custom_ladder(db, *, rows: list[dict] | None = None) -> None:
    """Write canonical (or provided) custom rows into the world document."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1)
        db.add(meta)
        db.flush()
    existing = meta.bq_ladder if isinstance(meta.bq_ladder, dict) else {}
    extras = [row for row in (existing.get("_extra") or []) if isinstance(row, dict)]
    extras.extend(rows if rows is not None else canonical_custom_rows())
    meta.bq_ladder = {**existing, "_extra": extras}
    db.flush()
    db.commit()