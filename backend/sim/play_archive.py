"""
FILE GUIDE — compact / lazy historic play logs (SIM-298 C)
==========================================================
What this file does:
    Stores one play-log blob per game instead of a GameLog row per plate
    appearance. Current season and last season stay plain JSON (fast to open).
    Older seasons are gzip-compressed and can take longer to expand.
    Full verbose rows are still written when the world ``verbose_pbp`` setting
    is on, or when a day is simulated interactively.

Who calls it:
    The sim engine after each bulk game, the game-log API on read, and season
    rollover (which compresses seasons that are no longer current or last year).
"""

from __future__ import annotations

import gzip
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import CurrentSeasonState, Game, GameLog, GamePlayArchive, Player, WorldMeta
from backend.sim.log_writer import (
    describe_ghost_runner,
    describe_pitching_change,
    describe_plate_appearance,
    describe_steal,
)

# Seasons at or after (current - 1) stay uncompressed. Older seasons are historic.
_RECENT_SEASON_OFFSET = 1


def archive_encoding(*, game_season: int, current_season: int | None) -> str:
    """Return ``json`` for current year + last year, otherwise ``gzip``."""
    if current_season is None:
        return "json"
    if int(game_season) >= int(current_season) - _RECENT_SEASON_OFFSET:
        return "json"
    return "gzip"


def verbose_pbp_enabled(db: Session) -> bool:
    """True when bulk sim should also write full GameLog rows (world setting)."""
    cached = db.info.get("sim298_verbose_pbp")
    if cached is not None:
        return bool(cached)
    meta = db.get(WorldMeta, 1)
    enabled = bool(getattr(meta, "verbose_pbp", False)) if meta is not None else False
    db.info["sim298_verbose_pbp"] = enabled
    return enabled


def set_verbose_pbp(db: Session, enabled: bool) -> WorldMeta:
    """Commissioner toggle for full play-by-play rows during bulk sim."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    meta.verbose_pbp = bool(enabled)
    db.info["sim298_verbose_pbp"] = bool(enabled)
    db.flush()
    return meta


def current_season_year(db: Session) -> int | None:
    """Live season year, cached on the session for the rest of a bulk run."""
    cached = db.info.get("sim298_current_season")
    if cached is not None:
        return int(cached)
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return None
    year = int(state.season)
    db.info["sim298_current_season"] = year
    return year


def encode_events(events: list, encoding: str) -> bytes:
    """Pack plate-appearance codes into JSON bytes, optionally gzipped.

    SIM-445: when any event carries a trailing state dict, bump to ``v: 3``.
    Older ``v: 1`` blobs without state remain readable.
    """
    packed = [_json_event(event) for event in events]
    version = 3 if any(isinstance(item[-1], dict) for item in packed if item) else 1
    raw = json.dumps({"v": version, "e": packed}, separators=(",", ":")).encode("utf-8")
    if encoding == "gzip":
        return gzip.compress(raw, compresslevel=6)
    return raw


def decode_payload(encoding: str, payload: bytes | memoryview | str) -> dict[str, Any]:
    """Undo ``encode_events`` / historic compaction. Gzip is the slower path."""
    blob = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    if encoding == "gzip":
        blob = gzip.decompress(blob)
    data = json.loads(blob.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Play archive payload is not an object.")
    return data


def store_play_archive(db: Session, game: Game, events: list | None) -> None:
    """Persist compact events for one game. Empty lists are ignored."""
    if not events:
        return
    encoding = archive_encoding(game_season=int(game.season), current_season=current_season_year(db))
    payload = encode_events(events, encoding)
    row = db.get(GamePlayArchive, game.id)
    if row is None:
        db.add(GamePlayArchive(game_id=game.id, encoding=encoding, payload=payload))
    else:
        row.encoding = encoding
        row.payload = payload


def clear_play_archive(db: Session, game_id: int) -> None:
    """Drop a compact blob when full GameLog rows are the source of truth."""
    row = db.get(GamePlayArchive, game_id)
    if row is not None:
        db.delete(row)


def expand_play_archive(db: Session, archive: GamePlayArchive) -> list[dict]:
    """Turn a stored blob into the same dict shape as ``game_log_payload``."""
    data = decode_payload(archive.encoding, archive.payload)
    version = int(data.get("v") or 1)
    # v2/v3 line format (historic compaction from GameLog rows).
    if version >= 2 and "lines" in data:
        lines = list(data.get("lines") or [])
        names = _player_names(db, _ids_from_lines(lines))
        return [
            _with_state_fields(
                {
                    "id": index,
                    "inning": int(line.get("i") or 0),
                    "half": line.get("h") or "",
                    "event_text": line.get("t") or "",
                    "batter_id": line.get("b"),
                    "batter_name": names.get(line.get("b")),
                    "pitcher_id": line.get("p"),
                    "pitcher_name": names.get(line.get("p")),
                },
                line.get("s"),
            )
            for index, line in enumerate(lines, start=1)
        ]

    # v1 / v3 compact event tuples (``e`` array).
    events = list(data.get("e") or [])
    names = _player_names(db, _ids_from_events(events))
    expanded: list[dict] = []
    for index, event in enumerate(events, start=1):
        expanded.append(_expand_event(index, event, names))
    return expanded


def compact_historic_play_logs(db: Session, *, current_season: int) -> int:
    """
    Gzip play logs for seasons older than last year.

    Current year and the previous year are left as fast JSON (or full GameLog
    rows). Returns how many games were rewritten.
    """
    historic_through = int(current_season) - 2
    db.info["sim298_current_season"] = int(current_season)
    if historic_through < 1:
        return 0

    changed = 0
    log_rows = list(
        db.scalars(
            select(GameLog)
            .join(Game, Game.id == GameLog.game_id)
            .where(Game.season <= historic_through)
            .order_by(GameLog.game_id, GameLog.inning, GameLog.id)
        ).all()
    )
    grouped: dict[int, list[GameLog]] = {}
    for row in log_rows:
        grouped.setdefault(int(row.game_id), []).append(row)
    for game_id, rows in grouped.items():
        lines = []
        for row in rows:
            line = {
                "i": int(row.inning),
                "h": row.half,
                "t": row.event_text,
                "b": row.batter_id,
                "p": row.pitcher_id,
            }
            if getattr(row, "state", None):
                line["s"] = row.state
            lines.append(line)
        has_state = any("s" in line for line in lines)
        raw = json.dumps(
            {"v": 3 if has_state else 2, "lines": lines},
            separators=(",", ":"),
        ).encode("utf-8")
        payload = gzip.compress(raw, compresslevel=6)
        archive = db.get(GamePlayArchive, game_id)
        if archive is None:
            db.add(GamePlayArchive(game_id=game_id, encoding="gzip", payload=payload))
        else:
            archive.encoding = "gzip"
            archive.payload = payload
        for row in rows:
            db.delete(row)
        changed += 1

    archives = list(
        db.scalars(
            select(GamePlayArchive)
            .join(Game, Game.id == GamePlayArchive.game_id)
            .where(
                Game.season <= historic_through,
                GamePlayArchive.encoding != "gzip",
            )
        ).all()
    )
    folded = set(grouped)
    for archive in archives:
        if int(archive.game_id) in folded:
            continue
        raw = bytes(archive.payload)
        archive.payload = gzip.compress(raw, compresslevel=6)
        archive.encoding = "gzip"
        changed += 1
    return changed


def _json_event(event: Any) -> list:
    if isinstance(event, tuple):
        return list(event)
    if isinstance(event, list):
        return event
    raise TypeError(f"Play event must be a list or tuple, got {type(event)!r}.")


def _player_names(db: Session, player_ids: set[int]) -> dict[int, str]:
    if not player_ids:
        return {}
    return {
        int(player.id): player.name
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    }


def _event_state(event: list | tuple | None) -> dict | None:
    """Trailing dict on a compact event is the SIM-445 scorebug snapshot."""
    if not event:
        return None
    last = event[-1]
    return last if isinstance(last, dict) else None


def _with_state_fields(row: dict, raw_state: dict | None) -> dict:
    """Flatten compact state keys onto the API log row (graceful when missing)."""
    if not isinstance(raw_state, dict):
        return row
    mask = int(raw_state.get("b") or 0)
    row["outs"] = int(raw_state["o"]) if raw_state.get("o") is not None else None
    row["bases"] = {
        "first": bool(mask & 1),
        "second": bool(mask & 2),
        "third": bool(mask & 4),
    }
    row["away_score"] = int(raw_state["as"]) if raw_state.get("as") is not None else None
    row["home_score"] = int(raw_state["hs"]) if raw_state.get("hs") is not None else None
    if raw_state.get("bb") is not None:
        row["balls"] = int(raw_state["bb"])
    if raw_state.get("k") is not None:
        row["strikes"] = int(raw_state["k"])
    return row


def expand_log_state(raw_state: dict | None) -> dict:
    """Public helper for serializers / tests — same shape as API extras."""
    return _with_state_fields({}, raw_state)


def _ids_from_events(events: list) -> set[int]:
    found: set[int] = set()
    for event in events:
        if not event or len(event) < 5:
            continue
        for value in (event[3], event[4]):
            if isinstance(value, int) and value > 0:
                found.add(value)
        # Index 8 is optional fielder id for errors; may be a state dict on short events.
        if len(event) > 8 and isinstance(event[8], int) and event[8] > 0:
            found.add(event[8])
    return found


def _ids_from_lines(lines: list) -> set[int]:
    found: set[int] = set()
    for line in lines:
        for key in ("b", "p"):
            value = line.get(key)
            if isinstance(value, int) and value > 0:
                found.add(value)
    return found


def _name(names: dict[int, str], player_id: int | None) -> str:
    if not isinstance(player_id, int) or player_id <= 0:
        return "Player"
    return names.get(player_id) or "Player"


def _expand_event(index: int, event: list, names: dict[int, str]) -> dict:
    kind = event[0] if event else ""
    inning = int(event[1]) if len(event) > 1 else 0
    half = event[2] if len(event) > 2 else ""
    batter_id = event[3] if len(event) > 3 else None
    pitcher_id = event[4] if len(event) > 4 else None
    extra_a = event[5] if len(event) > 5 else ""
    extra_b = int(event[6]) if len(event) > 6 and event[6] is not None else 0
    extra_c = int(event[7]) if len(event) > 7 and event[7] is not None else 0
    batter_name = _name(names, batter_id if isinstance(batter_id, int) else None)
    pitcher_name = _name(names, pitcher_id if isinstance(pitcher_id, int) else None)

    if kind == "pa":
        fielder_name = None
        if str(extra_a) == "error" and len(event) > 8 and isinstance(event[8], int):
            named = _name(names, event[8])
            fielder_name = None if named == "Player" else named
        text = describe_plate_appearance(
            str(extra_a), batter_name, pitcher_name, extra_b, extra_c, fielder_name=fielder_name
        )
    elif kind == "sb":
        text = describe_steal(batter_name, bool(extra_a))
    elif kind == "pc":
        text = describe_pitching_change(str(extra_a or "Team"), batter_name, pitcher_name)
    elif kind == "ph":
        text = f"Pinch-hitter {batter_name} bats for the pitcher."
    elif kind == "gh":
        text = describe_ghost_runner(batter_name)
    else:
        text = f"{batter_name} completes a plate appearance."

    return _with_state_fields(
        {
            "id": index,
            "inning": inning,
            "half": half,
            "event_text": text,
            "batter_id": batter_id if isinstance(batter_id, int) and batter_id > 0 else None,
            "batter_name": batter_name if isinstance(batter_id, int) and batter_id > 0 else None,
            "pitcher_id": pitcher_id if isinstance(pitcher_id, int) and pitcher_id > 0 else None,
            "pitcher_name": pitcher_name if isinstance(pitcher_id, int) and pitcher_id > 0 else None,
        },
        _event_state(event),
    )
