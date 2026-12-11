"""FILE GUIDE
SIM-407 — Import Logos workflow tests.

Covers scan → detect (path/hash) → proposal queue → preview → apply with
operation history. Active/Historical stay protected; imports never become Active
or rewrite entity assignments.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import (
    classify,
    config,
    db,
    import_workflow,
    operations,
    proposals,
    scanner,
    service,
)
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def logo_mgmt_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    external = tmp_path / "external_drop"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    external.mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), color).save(path)

    active_png = game_root / "teams" / "test_city_hawks_0e2443_5cb1e3.png"
    historical_png = game_root / "teams" / "old_city_bears_small.png"
    library_png = new_root / "!A" / "already_in_library.png"
    external_new = external / "fresh_import_mark.png"
    # Exact hash duplicate of library asset — should link, not create a new identity.
    external_dup = external / "fresh_import_mark_copy.png"
    # Exact hash of Active logo — protected hash match, no new Active.
    external_active_dup = external / "looks_like_active.png"

    _write_png(active_png)
    _write_png(historical_png, (200, 40, 40, 255))
    _write_png(library_png, (40, 160, 60, 255))
    _write_png(external_new, (10, 120, 200, 255))
    Image.open(library_png).save(external_dup)  # identical bytes to library
    Image.open(active_png).save(external_active_dup)

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "external": external,
        "active_png": active_png,
        "historical_png": historical_png,
        "library_png": library_png,
        "external_new": external_new,
        "external_dup": external_dup,
        "external_active_dup": external_active_dup,
        "data_dir": data_dir,
    }


def _seed_inventory(env, monkeypatch):
    monkeypatch.setattr(
        classify,
        "collect_active_logo_paths",
        lambda session=None: {str(env["active_png"].resolve())},
    )
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_import_scan_detects_known_and_queues_new(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _seed_inventory(env, monkeypatch)

    result = import_workflow.run_import_scan(
        sources=[str(env["external"])],
        use_new_library=False,
        generate_proposals=True,
        db_path=env["db_path"],
    )
    assert result["ok"] is True
    summary = result["summary"]
    assert summary["new_assets"] == 1
    assert summary["already_known"] >= 1
    assert summary["protected_matches"] >= 1
    assert summary["assigns_entities"] is False
    assert summary["proposals_created"] >= 1

    session = result["session"]
    detects = {item["detect_status"] for item in session["items"]}
    assert import_workflow.DETECT_NEW in detects
    assert import_workflow.DETECT_KNOWN_HASH in detects
    assert import_workflow.DETECT_PROTECTED_HASH in detects

    conn = db.connect(env["db_path"])
    try:
        active = conn.execute(
            "SELECT status FROM assets WHERE current_filename = ?",
            (env["active_png"].name,),
        ).fetchone()
        hist = conn.execute(
            "SELECT status FROM assets WHERE current_filename = ?",
            (env["historical_png"].name,),
        ).fetchone()
        new_rows = conn.execute(
            "SELECT status, review_status FROM assets WHERE current_filename = ?",
            (env["external_new"].name,),
        ).fetchone()
        # Hash-linked external dup must not create a second identity for library content.
        lib_hash_count = conn.execute(
            """
            SELECT COUNT(*) AS c FROM assets a
            JOIN assets b ON a.content_hash = b.content_hash
            WHERE b.current_filename = ?
            """,
            (env["library_png"].name,),
        ).fetchone()["c"]
    finally:
        conn.close()

    assert active["status"] == "Active"
    assert hist["status"] == "Historical"
    assert new_rows["status"] in {"New", "In Review"}
    assert new_rows["status"] != "Active"
    # Library file + no extra identity for the external duplicate.
    assert lib_hash_count == 1

    prop = proposals.get_proposal_for_asset(
        next(
            i["asset_id"]
            for i in session["items"]
            if i["detect_status"] == import_workflow.DETECT_NEW
        ),
        db_path=env["db_path"],
    )
    assert prop is not None
    assert prop["source"] == import_workflow.SOURCE_IMPORT


def test_import_apply_copies_and_writes_operations(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _seed_inventory(env, monkeypatch)

    scan = import_workflow.run_import_scan(
        sources=[str(env["external"])],
        use_new_library=False,
        generate_proposals=True,
        db_path=env["db_path"],
    )
    session_id = scan["session_id"]
    preview = import_workflow.preview_import_apply(session_id, db_path=env["db_path"])
    assert preview["ok"] is True
    assert preview["assigns_entities"] is False
    assert preview["protects_active_historical"] is True
    assert preview["collision_count"] == 0
    assert preview["copy_count"] >= 1

    # Capture Active/Historical paths before apply.
    conn = db.connect(env["db_path"])
    try:
        before = {
            row["current_filename"]: (row["current_path"], row["status"])
            for row in conn.execute(
                "SELECT current_filename, current_path, status FROM assets "
                "WHERE status IN ('Active', 'Historical')"
            )
        }
    finally:
        conn.close()

    applied = import_workflow.run_import_apply(
        session_id, confirm=True, db_path=env["db_path"]
    )
    assert applied["ok"] is True
    assert applied["assigns_entities"] is False
    assert applied["applied"] >= 1
    assert applied["operation_id"]

    dest = env["new_root"] / "_imports"
    assert dest.is_dir()
    copied = list(dest.rglob("fresh_import_mark.png"))
    assert copied, "Expected imported file under managed _imports layout"

    conn = db.connect(env["db_path"])
    try:
        after = {
            row["current_filename"]: (row["current_path"], row["status"])
            for row in conn.execute(
                "SELECT current_filename, current_path, status FROM assets "
                "WHERE status IN ('Active', 'Historical')"
            )
        }
        imported = conn.execute(
            "SELECT status, current_path, review_status FROM assets "
            "WHERE current_filename = ?",
            ("fresh_import_mark.png",),
        ).fetchone()
        op = conn.execute(
            "SELECT action_type, status FROM operations WHERE operation_id = ?",
            (applied["operation_id"],),
        ).fetchone()
        op_items = conn.execute(
            "SELECT COUNT(*) AS c FROM operation_items WHERE operation_id = ? AND status = ?",
            (applied["operation_id"], operations.ITEM_APPLIED),
        ).fetchone()["c"]
    finally:
        conn.close()

    assert before == after
    assert imported["status"] == "Organized"
    assert imported["status"] != "Active"
    assert "_imports" in imported["current_path"]
    assert op["action_type"] == operations.ACTION_IMPORT_APPLY
    assert op["status"] == operations.STATUS_COMPLETED
    assert op_items >= 1

    stats = import_workflow.import_overview_stats(env["db_path"])
    assert stats["recently_imported"] >= 1


def test_import_api_endpoints(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _seed_inventory(env, monkeypatch)
    monkeypatch.setattr(service, "config", config)
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.service.config.THUMB_DIR", env["data_dir"] / "thumbs")
    monkeypatch.setattr("backend.logo_management.service.config.NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.import_workflow.config.DB_PATH", env["db_path"])
    monkeypatch.setattr(
        "backend.logo_management.import_workflow.config.NEW_LIBRARY_ROOT", env["new_root"]
    )
    monkeypatch.setattr(
        "backend.logo_management.import_workflow.config.THUMB_DIR", env["data_dir"] / "thumbs"
    )
    monkeypatch.setattr(
        "backend.logo_management.import_workflow.config.DATA_DIR", env["data_dir"]
    )

    # Sync path via service helper (background would race in TestClient).
    scan = service.run_import_scan_sync(
        {
            "sources": [str(env["external"])],
            "use_new_library": False,
            "generate_proposals": True,
        },
        db_path=env["db_path"],
    )
    session_id = scan["session_id"]

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    body = overview.json()
    assert body["sections"]
    import_section = next(s for s in body["sections"] if s["id"] == "import")
    assert import_section["ready"] is True
    assert "pending_imports" in body

    detail = client.get(f"/api/logo-management/import/sessions/{session_id}")
    assert detail.status_code == 200
    assert detail.json()["session_id"] == session_id

    preview = client.post(
        f"/api/logo-management/import/sessions/{session_id}/preview", json={}
    )
    assert preview.status_code == 200
    assert preview.json()["assigns_entities"] is False

    apply_result = service.run_import_apply_sync(
        session_id, {"confirm": True}, db_path=env["db_path"]
    )
    assert apply_result["ok"] is True
    assert apply_result["assigns_entities"] is False
