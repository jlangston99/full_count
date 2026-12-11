"""FILE GUIDE
SIM-406 — Operations history, progress controls, export, and safe rollback.

Shared schema with SIM-404 apply writers. Verifies list/filter, pause flags,
export, conflict-abort rollback, and successful reverse of rename+categories.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import categories, classify, config, db, operations, scanner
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
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), color).save(path)

    active_png = game_root / "teams" / "test_city_hawks_0e2443_5cb1e3.png"
    new_a = new_root / "!A" / "unsorted_mark.png"
    _write_png(active_png)
    _write_png(new_a, (40, 160, 60, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(
        classify, "collect_active_logo_paths", lambda session=None: {str(active_png.resolve())}
    )

    scanner.run_scan(include_new_library=True, db_path=db_path)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "active_png": active_png,
        "new_a": new_a,
        "data_dir": data_dir,
    }


def _asset_by_name(db_path: Path, name: str) -> dict:
    conn = db.connect(db_path)
    row = conn.execute(
        "SELECT * FROM assets WHERE current_filename = ?", (name,)
    ).fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def _seed_completed_apply(env, *, rename: bool = True) -> dict:
    """Simulate a completed SIM-404 organize apply with before/after history."""
    db_path = env["db_path"]
    asset = _asset_by_name(db_path, env["new_a"].name)
    before_path = Path(asset["current_path"])
    after_name = "clean_mark.png" if rename else before_path.name
    after_path = before_path.with_name(after_name)

    cats = categories.list_categories(db_path=db_path)["items"]
    cat_id = cats[0]["category_id"]
    before_cats: list[str] = []
    after_cats = [cat_id]

    conn = db.connect(db_path)
    try:
        op = operations.create_operation(
            conn,
            action_type=operations.ACTION_ORGANIZE_APPLY,
            total_items=1,
            message="Test apply",
        )
        item = operations.add_operation_item(
            conn,
            operation_id=op["operation_id"],
            sequence=0,
            asset_id=asset["asset_id"],
            status=operations.ITEM_PENDING,
            before_path=str(before_path),
            after_path=str(after_path),
            before_filename=before_path.name,
            after_filename=after_name,
            before_asset_status=asset["status"],
            after_asset_status=config.STATUS_ORGANIZED,
            before_category_ids=before_cats,
            after_category_ids=after_cats,
            reversible=True,
        )
        if rename and before_path != after_path:
            shutil.move(str(before_path), str(after_path))
        conn.execute(
            """
            UPDATE assets SET
                current_path = ?,
                current_filename = ?,
                status = ?,
                updated_at = ?
            WHERE asset_id = ?
            """,
            (
                str(after_path),
                after_name,
                config.STATUS_ORGANIZED,
                operations.utc_now(),
                asset["asset_id"],
            ),
        )
        conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (asset["asset_id"],))
        conn.execute(
            """
            INSERT INTO asset_categories (asset_id, category_id, assigned_at)
            VALUES (?, ?, ?)
            """,
            (asset["asset_id"], cat_id, operations.utc_now()),
        )
        operations.update_operation_item(
            conn,
            item["item_id"],
            status=operations.ITEM_APPLIED,
            after_path=str(after_path),
            after_filename=after_name,
            after_asset_status=config.STATUS_ORGANIZED,
            after_category_ids=after_cats,
            reversible=True,
        )
        operations.recount_operation(conn, op["operation_id"])
        operations.update_operation(
            conn,
            op["operation_id"],
            status=operations.OP_COMPLETED,
            started_at=operations.utc_now(),
            finished_at=operations.utc_now(),
            message="Test apply completed.",
        )
        conn.commit()
        return {
            "operation_id": op["operation_id"],
            "item_id": item["item_id"],
            "asset_id": asset["asset_id"],
            "before_path": str(before_path),
            "after_path": str(after_path),
            "before_name": before_path.name,
            "after_name": after_name,
            "cat_id": cat_id,
        }
    finally:
        conn.close()


def test_list_and_detail_api(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    seeded = _seed_completed_apply(env)

    listed = client.get("/api/logo-management/operations")
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] >= 1
    assert body["sync_note"]
    assert any(i["operation_id"] == seeded["operation_id"] for i in body["items"])

    detail = client.get(f"/api/logo-management/operations/{seeded['operation_id']}")
    assert detail.status_code == 200
    op = detail.json()
    assert op["status"] == "completed"
    assert op["reversible"] is True
    assert len(op["items"]) == 1
    assert op["items"][0]["status"] == "applied"

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    ov = overview.json()
    assert ov["sections"]
    ops_section = next(s for s in ov["sections"] if s["id"] == "operations")
    assert ops_section["ready"] is True
    assert any(r["operation_id"] == seeded["operation_id"] for r in ov.get("recent_operations") or [])


def test_pause_cancel_flags_and_export(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    conn = db.connect(env["db_path"])
    try:
        asset = _asset_by_name(env["db_path"], env["new_a"].name)
        op = operations.create_operation(
            conn, action_type=operations.ACTION_ORGANIZE_APPLY, total_items=1
        )
        operations.add_operation_item(
            conn,
            operation_id=op["operation_id"],
            sequence=0,
            asset_id=asset["asset_id"],
            status=operations.ITEM_PENDING,
            before_path=asset["current_path"],
            after_path=asset["current_path"],
            before_filename=asset["current_filename"],
            after_filename=asset["current_filename"],
        )
        operations.update_operation(
            conn,
            op["operation_id"],
            status=operations.OP_RUNNING,
            started_at=operations.utc_now(),
        )
        conn.commit()
        operation_id = op["operation_id"]
    finally:
        conn.close()

    paused = client.post(f"/api/logo-management/operations/{operation_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["ok"] is True

    # Worker would acknowledge; simulate pause status for cancel-from-paused path
    conn = db.connect(env["db_path"])
    try:
        operations.update_operation(conn, operation_id, status=operations.OP_PAUSED)
        conn.commit()
    finally:
        conn.close()

    cancelled = client.post(f"/api/logo-management/operations/{operation_id}/cancel")
    assert cancelled.status_code == 200

    exported = client.get(
        f"/api/logo-management/operations/{operation_id}/export",
        params={"format": "json"},
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/json")
    payload = json.loads(exported.content)
    assert payload["operation_id"] == operation_id

    csv_export = client.get(
        f"/api/logo-management/operations/{operation_id}/export",
        params={"format": "csv"},
    )
    assert csv_export.status_code == 200
    assert "item_id" in csv_export.text


def test_rollback_success_restores_path_and_categories(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    seeded = _seed_completed_apply(env, rename=True)

    assert Path(seeded["after_path"]).is_file()
    assert not Path(seeded["before_path"]).exists()

    preview = client.get(
        f"/api/logo-management/operations/{seeded['operation_id']}/rollback-preview"
    )
    assert preview.status_code == 200
    assert preview.json()["safe"] is True

    result = client.post(f"/api/logo-management/operations/{seeded['operation_id']}/rollback")
    assert result.status_code == 200
    body = result.json()
    assert body["ok"] is True
    assert body["reversed_count"] == 1
    assert Path(seeded["before_path"]).is_file()
    assert not Path(seeded["after_path"]).exists()

    asset = _asset_by_name(env["db_path"], seeded["before_name"])
    assert asset["current_path"] == seeded["before_path"]
    assert asset["status"] == "New"

    members = categories.get_asset_memberships(seeded["asset_id"], db_path=env["db_path"])
    assert members["count"] == 0
    assert members["memberships"] == []

    source = client.get(f"/api/logo-management/operations/{seeded['operation_id']}")
    assert source.json()["status"] == "rolled_back"
    assert source.json()["reversible"] is False


def test_rollback_aborts_on_conflict_without_mutation(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    seeded = _seed_completed_apply(env, rename=True)

    # Corrupt after-state: rename file again so history no longer matches.
    after = Path(seeded["after_path"])
    drifted = after.with_name("drifted_elsewhere.png")
    after.rename(drifted)
    conn = db.connect(env["db_path"])
    try:
        conn.execute(
            "UPDATE assets SET current_path = ?, current_filename = ? WHERE asset_id = ?",
            (str(drifted), drifted.name, seeded["asset_id"]),
        )
        conn.commit()
    finally:
        conn.close()

    result = client.post(f"/api/logo-management/operations/{seeded['operation_id']}/rollback")
    assert result.status_code == 409
    body = result.json()["detail"]
    assert body["ok"] is False
    assert body["aborted"] is True
    assert body["partial"] is False

    # Drifted file untouched; original before path still absent.
    assert drifted.is_file()
    assert not Path(seeded["before_path"]).exists()

    source = client.get(f"/api/logo-management/operations/{seeded['operation_id']}")
    assert source.json()["status"] == "completed"


def test_reconcile_marks_stranded_running_as_paused(logo_mgmt_env):
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    conn = db.connect(env["db_path"])
    try:
        op = operations.create_operation(
            conn, action_type=operations.ACTION_ORGANIZE_APPLY, total_items=2
        )
        operations.add_operation_item(
            conn,
            operation_id=op["operation_id"],
            sequence=0,
            asset_id=asset["asset_id"],
            status=operations.ITEM_APPLIED,
            before_path=asset["current_path"],
            after_path=asset["current_path"],
            before_filename=asset["current_filename"],
            after_filename=asset["current_filename"],
            before_asset_status=asset["status"],
            after_asset_status=asset["status"],
            reversible=True,
        )
        operations.add_operation_item(
            conn,
            operation_id=op["operation_id"],
            sequence=1,
            asset_id=asset["asset_id"],
            status=operations.ITEM_PENDING,
            before_path=asset["current_path"],
            after_path=asset["current_path"],
            before_filename=asset["current_filename"],
            after_filename="pending.png",
        )
        operations.recount_operation(conn, op["operation_id"])
        operations.update_operation(
            conn,
            op["operation_id"],
            status=operations.OP_RUNNING,
            started_at=operations.utc_now(),
        )
        conn.commit()
        operation_id = op["operation_id"]
    finally:
        conn.close()

    result = operations.reconcile_operation(operation_id, db_path=env["db_path"])
    assert result["ok"] is True
    assert result["adjusted"] is True
    assert result["pending"] == 1
    assert result["operation"]["status"] == "paused"


def test_writer_api_matches_sim404_contract(logo_mgmt_env):
    """SIM-404 apply.py relies on conn-first helpers and OP_*/ITEM_* constants."""
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    conn = db.connect(env["db_path"])
    try:
        op = operations.create_operation(
            conn,
            action_type=operations.ACTION_ORGANIZE_APPLY,
            total_items=1,
            meta={"from": "sim404"},
        )
        assert op["operation_id"]
        item = operations.add_operation_item(
            conn,
            operation_id=op["operation_id"],
            sequence=0,
            asset_id=asset["asset_id"],
            status=operations.ITEM_PENDING,
        )
        operations.update_operation_item(
            conn,
            item["item_id"],
            status=operations.ITEM_BLOCKED,
            error="collision",
            reversible=False,
        )
        operations.recount_operation(conn, op["operation_id"])
        operations.update_operation(
            conn,
            op["operation_id"],
            status=operations.OP_COMPLETED,
            finished_at=operations.utc_now(),
        )
        loaded = operations.get_operation(conn, op["operation_id"])
        assert loaded["status"] == operations.OP_COMPLETED
        assert loaded["collision_count"] == 1
        conn.commit()
    finally:
        conn.close()
