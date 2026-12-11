"""
================================================================================
FILE GUIDE — logo_review/server.py (stage 2: the review app)
================================================================================

What this script does:
    Runs a small web app on http://127.0.0.1:8010 where you look at duplicate
    logos and decide what to do with them. Port 8010 is used so it can run
    alongside the game backend on 8000.

How to run (from repo root):
    .\\.venv\\Scripts\\python -m scripts.logo_review.server

    Then open http://127.0.0.1:8010

What it does NOT do:
    It never renames, moves or deletes anything. Every choice you make is
    recorded in the reviewer database as a pending decision. apply.py is the
    only script that touches real files, and it shows you a dry-run first.
================================================================================
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.logo_review import config, db, defaults, naming
else:
    from . import config, db, defaults, naming

app = FastAPI(title="Logo Dedupe Reviewer", docs_url="/api/docs")

UI_DIR = Path(__file__).resolve().parent / "static"

QUEUE_LABELS = {
    "A": "Same-folder exact",
    "B": "Cross-folder exact",
    "C": "Near-duplicates",
}


def get_conn() -> sqlite3.Connection:
    return db.connect()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _member_rows(conn: sqlite3.Connection, set_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT f.id, f.path, f.folder_tag, f.filename, f.stem, f.ext, f.size,
               f.md5, f.dhash, f.width, f.height, f.has_alpha,
               m.distance,
               d.action AS decision, d.payload AS decision_payload
        FROM set_members m
        JOIN files f ON f.id = m.file_id
        LEFT JOIN decisions d ON d.file_id = f.id AND d.applied_at IS NULL
        WHERE m.set_id = ?
        ORDER BY f.folder_tag, f.filename
        """,
        (set_id,),
    ).fetchall()

    members = []
    for row in rows:
        member = dict(row)
        report = naming.analyse(member["stem"])
        member["naming"] = report
        # Name-only suggestion, so the card can show it without reading the
        # artwork. Colour sampling needs a disk read and stays on demand.
        cleaned = naming.clean_stem(member["stem"])
        member["suggested_name"] = cleaned if cleaned != member["stem"] else None
        member["needs_colors"] = not naming.trailing_hexes(cleaned) and not report["variant"]
        # Worth offering when the name would change, OR when it is already
        # tidy but has no colours for the game to read.
        member["can_suggest"] = member["suggested_name"] is not None or member["needs_colors"]
        # A file's md5 may appear elsewhere in the library under other tags.
        member["other_tags"] = [
            other["folder_tag"]
            for other in conn.execute(
                "SELECT DISTINCT folder_tag FROM files WHERE md5 = ? AND id != ?",
                (member["md5"], member["id"]),
            )
        ]
        members.append(member)
    return members


def _set_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    members = _member_rows(conn, row["id"])
    suggestions = defaults.suggest_for_set(row["queue"], members)
    for member in members:
        member["suggested"] = suggestions.get(member["id"], "keep")
    folders = sorted({member["folder_tag"] for member in members})
    return {
        "id": row["id"],
        "kind": row["kind"],
        "queue": row["queue"],
        "queue_label": QUEUE_LABELS.get(row["queue"], row["queue"]),
        "status": row["status"],
        "key": row["key"],
        "folder_tags": folders,
        "identical": row["kind"] == "exact",
        "members": members,
        "reclaimable": sum(
            member["size"] for member in members if member["suggested"] == "delete"
        ),
    }


@app.get("/api/summary")
def summary():
    conn = get_conn()
    try:
        queues = []
        for queue in ("A", "B", "C"):
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending "
                "FROM sets WHERE queue = ?",
                (queue,),
            ).fetchone()
            queues.append(
                {
                    "queue": queue,
                    "label": QUEUE_LABELS[queue],
                    "total": row["total"] or 0,
                    "pending": row["pending"] or 0,
                }
            )

        pending = conn.execute(
            """
            SELECT COUNT(*) AS n, COALESCE(SUM(f.size), 0) AS bytes
            FROM decisions d JOIN files f ON f.id = d.file_id
            WHERE d.action = 'delete' AND d.applied_at IS NULL
            """
        ).fetchone()
        counts = {
            row["action"]: row["n"]
            for row in conn.execute(
                "SELECT action, COUNT(*) AS n FROM decisions "
                "WHERE applied_at IS NULL GROUP BY action"
            )
        }
        return {
            "queues": queues,
            "indexed": conn.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"],
            "pending_deletes": pending["n"] or 0,
            "pending_bytes": pending["bytes"] or 0,
            "decision_counts": counts,
            "library_root": str(config.LIBRARY_ROOT),
            "last_index_at": db.get_meta(conn, "last_index_at"),
        }
    finally:
        conn.close()


@app.get("/api/sets")
def list_sets(queue: str = "A", status: str = "pending", limit: int = 12, after_id: int = 0):
    if queue not in QUEUE_LABELS:
        raise HTTPException(400, f"Unknown queue {queue!r}")
    conn = get_conn()
    try:
        clauses = ["queue = ?", "id > ?"]
        params: list = [queue, after_id]
        if status != "all":
            clauses.append("status = ?")
            params.append(status)
        params.append(min(limit, 50))
        rows = conn.execute(
            f"SELECT * FROM sets WHERE {' AND '.join(clauses)} ORDER BY id LIMIT ?",
            params,
        ).fetchall()
        return {"sets": [_set_payload(conn, row) for row in rows]}
    finally:
        conn.close()


@app.get("/api/sets/{set_id}")
def get_set(set_id: int):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such set")
        return _set_payload(conn, row)
    finally:
        conn.close()


class DecisionIn(BaseModel):
    file_id: int
    action: str          # keep | delete | rename | move
    payload: str | None = None
    set_id: int | None = None


@app.post("/api/decisions")
def record_decision(decision: DecisionIn):
    if decision.action not in {"keep", "delete", "rename", "move"}:
        raise HTTPException(400, f"Unknown action {decision.action!r}")
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM files WHERE id = ?", (decision.file_id,)).fetchone():
            raise HTTPException(404, "No such file")

        if decision.action == "keep":
            # 'keep' is the absence of an instruction, so clear any prior one.
            conn.execute(
                "DELETE FROM decisions WHERE file_id = ? AND applied_at IS NULL",
                (decision.file_id,),
            )
        else:
            conn.execute(
                """
                INSERT INTO decisions (file_id, set_id, action, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_id) DO UPDATE SET
                    action = excluded.action,
                    payload = excluded.payload,
                    set_id = excluded.set_id,
                    created_at = excluded.created_at,
                    applied_at = NULL
                """,
                (decision.file_id, decision.set_id, decision.action, decision.payload, _now()),
            )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


class SetStatusIn(BaseModel):
    status: str          # pending | done


@app.post("/api/sets/{set_id}/status")
def set_status(set_id: int, body: SetStatusIn):
    if body.status not in {"pending", "done"}:
        raise HTTPException(400, "status must be 'pending' or 'done'")
    conn = get_conn()
    try:
        conn.execute("UPDATE sets SET status = ? WHERE id = ?", (body.status, set_id))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/sets/{set_id}/accept")
def accept_defaults(set_id: int):
    """Record the suggested keep/delete split, then mark the set reviewed."""
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such set")
        members = _member_rows(conn, set_id)
        suggestions = defaults.suggest_for_set(row["queue"], members)
        stamp = _now()
        for file_id, action in suggestions.items():
            if action == "delete":
                conn.execute(
                    """
                    INSERT INTO decisions (file_id, set_id, action, payload, created_at)
                    VALUES (?, ?, 'delete', NULL, ?)
                    ON CONFLICT(file_id) DO UPDATE SET
                        action = 'delete', payload = NULL, applied_at = NULL
                    """,
                    (file_id, set_id, stamp),
                )
            else:
                conn.execute(
                    "DELETE FROM decisions WHERE file_id = ? AND applied_at IS NULL",
                    (file_id,),
                )
        conn.execute("UPDATE sets SET status = 'done' WHERE id = ?", (set_id,))
        conn.commit()
        deletes = sum(1 for action in suggestions.values() if action == "delete")
        return {"ok": True, "deletes": deletes}
    finally:
        conn.close()


@app.get("/api/sets/{set_id}/suggest")
def suggest_group_name(set_id: int):
    """One spec-compliant name for every copy in an exact-duplicate set.

    All members are byte-identical, so they are the same logo filed under
    different tags and should carry the same filename. The suggestion is built
    from whichever member is already closest to the spec.
    """
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such set")
        if row["kind"] != "exact":
            raise HTTPException(400, "Group rename only applies to identical copies")

        members = _member_rows(conn, set_id)
        best_id = defaults.pick_keeper(members)
        best = next(member for member in members if member["id"] == best_id)

        result = naming.suggest(Path(best["path"]), best["stem"], with_colors=True)
        result["based_on"] = best["filename"]
        # Same folder twice means one copy will pick up a numeric suffix.
        tags = [member["folder_tag"] for member in members]
        result["collisions"] = len(tags) - len(set(tags))
        result["targets"] = [
            {"id": member["id"], "folder_tag": member["folder_tag"], "filename": member["filename"]}
            for member in members
        ]
        return result
    finally:
        conn.close()


@app.get("/api/files/{file_id}/suggest")
def suggest_name(file_id: int, colors: bool = True):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such file")
        result = naming.suggest(Path(row["path"]), row["stem"], with_colors=colors)
        result["current"] = row["stem"]
        result["ext"] = row["ext"]
        return result
    finally:
        conn.close()


@app.get("/api/folders")
def folders():
    """Every tag folder in the library, for the move dropdown."""
    conn = get_conn()
    try:
        return {
            "folders": [
                {"tag": row["folder_tag"], "files": row["n"]}
                for row in conn.execute(
                    "SELECT folder_tag, COUNT(*) AS n FROM files "
                    "GROUP BY folder_tag ORDER BY folder_tag"
                )
            ]
        }
    finally:
        conn.close()


@app.get("/api/decisions")
def list_decisions(limit: int = 200):
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT d.id, d.file_id, d.action, d.payload, d.created_at,
                   f.filename, f.folder_tag, f.size
            FROM decisions d JOIN files f ON f.id = d.file_id
            WHERE d.applied_at IS NULL
            ORDER BY d.id DESC LIMIT ?
            """,
            (min(limit, 1000),),
        ).fetchall()
        return {"decisions": [dict(row) for row in rows]}
    finally:
        conn.close()


@app.delete("/api/decisions/{file_id}")
def clear_decision(file_id: int):
    conn = get_conn()
    try:
        conn.execute("DELETE FROM decisions WHERE file_id = ? AND applied_at IS NULL", (file_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.get("/thumb/{md5}")
def thumbnail(md5: str):
    if not md5.isalnum():
        raise HTTPException(400, "bad hash")
    path = config.THUMB_DIR / f"{md5}.png"
    if not path.exists():
        raise HTTPException(404, "No thumbnail")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@app.get("/full/{file_id}")
def full_image(file_id: int):
    conn = get_conn()
    try:
        row = conn.execute("SELECT path, ext FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such file")
        path = Path(row["path"])
        # Only ever serve files from inside the configured library.
        try:
            path.resolve().relative_to(config.LIBRARY_ROOT.resolve())
        except ValueError:
            raise HTTPException(403, "Outside the library root")
        if not path.exists():
            raise HTTPException(404, "File missing from disk")
        return FileResponse(path)
    finally:
        conn.close()


@app.get("/")
def home():
    return FileResponse(UI_DIR / "index.html")


@app.exception_handler(sqlite3.OperationalError)
def db_error(_request, exc: sqlite3.OperationalError):
    return JSONResponse(
        status_code=503,
        content={"detail": f"Database busy or missing: {exc}. Has the index been built?"},
    )


if UI_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")


def main() -> int:
    import uvicorn

    if not config.DB_PATH.exists():
        print(f"No index at {config.DB_PATH}", file=sys.stderr)
        print("Run first: python -m scripts.logo_review.index", file=sys.stderr)
        return 1

    conn = db.connect()
    sets = conn.execute("SELECT COUNT(*) AS n FROM sets").fetchone()["n"]
    conn.close()
    if sets == 0:
        print("No duplicate sets yet. Run: python -m scripts.logo_review.grouping", file=sys.stderr)
        return 1

    print(f"Logo reviewer at http://{config.SERVER_HOST}:{config.SERVER_PORT}")
    uvicorn.run(app, host=config.SERVER_HOST, port=config.SERVER_PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
