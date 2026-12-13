"""FILE GUIDE
SIM-564 — Organize reviews a whole visual variant group as one decision.

Covers read-time grouping (existing variant_groups only), group apply as one
Operations batch, rollback, split-to-solo, name-collision suffixes, and
requires-edit when members already disagree on folders.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import (
    categories,
    classify,
    config,
    db,
    operations,
    organize_groups,
    proposals,
    scanner,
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
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color, size=(32, 32)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size, color).save(path)

    hawks = new_root / "!A" / "hawks.png"
    hawks_alt = new_root / "!A" / "hawks_alt.png"
    hawks_small = new_root / "!A" / "hawks_small.png"
    lonely = new_root / "!A" / "lonely_mark.png"
    _write_png(hawks, (20, 80, 160, 255), (64, 64))
    _write_png(hawks_alt, (22, 82, 162, 255), (64, 64))
    _write_png(hawks_small, (20, 80, 160, 255), (32, 32))
    _write_png(lonely, (200, 40, 40, 255), (40, 40))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())

    scanner.run_scan(include_new_library=True, db_path=db_path)

    return {
        "db_path": db_path,
        "new_root": new_root,
        "hawks": hawks,
        "hawks_alt": hawks_alt,
        "hawks_small": hawks_small,
        "lonely": lonely,
        "data_dir": data_dir,
        "thumbs": thumbs,
        "game_root": game_root,
    }


def _asset_by_name(db_path: Path, name: str) -> dict:
    conn = db.connect(db_path)
    row = conn.execute(
        "SELECT * FROM assets WHERE current_filename = ?", (name,)
    ).fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def _seed_variant_group(env, filenames: list[str], group_id: str = "vg-hawks") -> str:
    hashes = []
    for name in filenames:
        asset = _asset_by_name(env["db_path"], name)
        hashes.append(asset["content_hash"])
    conn = db.connect(env["db_path"])
    try:
        conn.execute(
            """
            INSERT INTO variant_groups(group_id, member_hashes, member_hash_count, max_similarity, built_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (group_id, json.dumps(hashes), len(hashes), 0.97, "2026-12-12T00:00:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    return group_id


def _queue_group(env, filenames: list[str], proposed: dict[str, str] | None = None) -> list[dict]:
    items = []
    for name in filenames:
        asset = _asset_by_name(env["db_path"], name)
        item = proposals.upsert_proposal(
            asset_id=asset["asset_id"],
            proposed_filename=(proposed or {}).get(name, name),
            proposed_category_ids=[],
            source="manual",
            db_path=env["db_path"],
        )
        items.append(item)
    return items


def test_proposals_api_exposes_group_and_read_time_cards(logo_mgmt_env, client, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    monkeypatch.setattr(config, "DATA_DIR", env["data_dir"])
    monkeypatch.setattr(config, "THUMB_DIR", env["thumbs"])
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr(config, "game_logos_dir", lambda: env["game_root"])

    group_id = _seed_variant_group(
        env, ["hawks.png", "hawks_alt.png", "hawks_small.png"]
    )
    _queue_group(env, ["hawks.png", "hawks_alt.png", "hawks_small.png", "lonely_mark.png"])

    listed = proposals.list_proposals(
        status="pending_review", grouped=True, db_path=env["db_path"]
    )
    assert listed["grouped"] is True
    assert listed["card_total"] == 2
    kinds = {card["kind"] for card in listed["cards"]}
    assert kinds == {"variant_group", "single"}
    group_card = next(card for card in listed["cards"] if card["kind"] == "variant_group")
    assert group_card["group_id"] == group_id
    assert group_card["member_count"] == 3
    assert len(group_card["member_ids"]) == 3
    assert group_card["count_label"] == "3 variants"

    for item in listed["items"]:
        assert "group_id" in item
        assert "member_ids" in item
        if item["current_filename"] == "lonely_mark.png":
            assert item["group_id"] is None
        else:
            assert item["group_id"] == group_id
            assert len(item["member_ids"]) == 3

    api = client.get(
        "/api/logo-management/proposals",
        params={"status": "pending_review", "grouped": True, "limit": 10},
    )
    assert api.status_code == 200
    body = api.json()
    assert body["card_total"] == 2
    assert any(card["kind"] == "variant_group" for card in body["cards"])


def test_group_apply_is_one_operations_batch_and_rollback(logo_mgmt_env):
    env = logo_mgmt_env
    group_id = _seed_variant_group(
        env, ["hawks.png", "hawks_alt.png", "hawks_small.png"]
    )
    _queue_group(
        env,
        ["hawks.png", "hawks_alt.png", "hawks_small.png"],
        {
            "hawks.png": "city_hawks.png",
            "hawks_alt.png": "city_hawks_alt.png",
            "hawks_small.png": "city_hawks_small.png",
        },
    )
    cats = categories.list_categories(db_path=env["db_path"])["items"]
    cat_id = cats[0]["category_id"]

    result = organize_groups.decide_group(
        group_id,
        action="approve",
        proposed_category_ids=[cat_id],
        db_path=env["db_path"],
    )
    assert result["ok"] is True
    assert result["writes_disk"] is True
    assert result["member_count"] == 3
    op_id = result["operation_id"]
    assert op_id

    op = operations.get_operation(op_id, db_path=env["db_path"])
    assert op["action_type"] == operations.ACTION_ORGANIZE_APPLY
    assert op["status"] == operations.OP_COMPLETED
    applied_items = [item for item in (op.get("items") or []) if item["status"] == "applied"]
    assert len(applied_items) == 3
    assert (op.get("meta") or {}).get("variant_group_id") == group_id

    names = {
        _asset_by_name(env["db_path"], name)["current_filename"]
        for name in ("city_hawks.png", "city_hawks_alt.png", "city_hawks_small.png")
    }
    assert names == {"city_hawks.png", "city_hawks_alt.png", "city_hawks_small.png"}
    assert not env["hawks"].exists()
    assert (env["new_root"] / "!A" / "city_hawks.png").is_file()

    preview = operations.preview_rollback(op_id, db_path=env["db_path"])
    assert preview["safe"] is True
    rolled = operations.rollback_operation(op_id, db_path=env["db_path"])
    assert rolled["ok"] is True
    assert rolled["reversed_count"] == 3
    assert env["hawks"].is_file()
    assert env["hawks_alt"].is_file()
    assert env["hawks_small"].is_file()
    assert not (env["new_root"] / "!A" / "city_hawks.png").exists()


def test_split_queues_member_alone(logo_mgmt_env):
    env = logo_mgmt_env
    group_id = _seed_variant_group(
        env, ["hawks.png", "hawks_alt.png", "hawks_small.png"]
    )
    queued = _queue_group(env, ["hawks.png", "hawks_alt.png", "hawks_small.png"])
    split_target = next(row for row in queued if row["current_filename"] == "hawks_alt.png")

    split = organize_groups.split_member(
        group_id,
        proposal_id=split_target["proposal_id"],
        db_path=env["db_path"],
    )
    assert split["ok"] is True
    remaining = split["remaining"]
    assert remaining["kind"] == "variant_group"
    assert remaining["member_count"] == 2
    assert split_target["proposal_id"] not in remaining["member_ids"]

    listed = proposals.list_proposals(
        status="pending_review", grouped=True, db_path=env["db_path"]
    )
    solo = next(
        card
        for card in listed["cards"]
        if card["representative"]["proposal_id"] == split_target["proposal_id"]
    )
    assert solo["kind"] == "single"
    assert solo["member_count"] == 1
    group_card = next(card for card in listed["cards"] if card["kind"] == "variant_group")
    assert group_card["member_count"] == 2


def test_group_apply_uniquifies_colliding_names(logo_mgmt_env):
    env = logo_mgmt_env
    group_id = _seed_variant_group(
        env, ["hawks.png", "hawks_alt.png", "hawks_small.png"]
    )
    _queue_group(
        env,
        ["hawks.png", "hawks_alt.png", "hawks_small.png"],
        {
            "hawks.png": "shared_hawks.png",
            "hawks_alt.png": "shared_hawks.png",
            "hawks_small.png": "shared_hawks.png",
        },
    )
    edited = organize_groups.edit_group(
        group_id,
        proposed_filename="shared_hawks.png",
        db_path=env["db_path"],
    )
    names = [Path(name).name.lower() for name in edited["filenames"]]
    assert len(names) == 3
    assert len(set(names)) == 3

    result = organize_groups.decide_group(
        group_id, action="approve", db_path=env["db_path"]
    )
    assert result["ok"] is True
    applied_names = []
    folder = env["new_root"] / "!A"
    for path in folder.iterdir():
        if path.suffix.lower() == ".png" and path.name != "lonely_mark.png":
            applied_names.append(path.name.lower())
    assert len(applied_names) == len(set(applied_names))
    assert len(applied_names) == 3


def test_disagreeing_folders_require_edit(logo_mgmt_env):
    env = logo_mgmt_env
    group_id = _seed_variant_group(env, ["hawks.png", "hawks_alt.png"])
    _queue_group(env, ["hawks.png", "hawks_alt.png"])
    cats = categories.list_categories(db_path=env["db_path"])["items"]
    assert len(cats) >= 2
    a = _asset_by_name(env["db_path"], "hawks.png")
    b = _asset_by_name(env["db_path"], "hawks_alt.png")
    categories.set_asset_memberships(a["asset_id"], [cats[0]["category_id"]], db_path=env["db_path"])
    categories.set_asset_memberships(b["asset_id"], [cats[1]["category_id"]], db_path=env["db_path"])

    listed = proposals.list_proposals(
        status="pending_review", grouped=True, db_path=env["db_path"]
    )
    card = next(item for item in listed["cards"] if item["kind"] == "variant_group")
    assert card["folders_disagree"] is True
    assert card["requires_edit"] is True

    with pytest.raises(organize_groups.OrganizeGroupError, match="disagree"):
        organize_groups.decide_group(group_id, action="approve", db_path=env["db_path"])

    organize_groups.edit_group(
        group_id,
        proposed_category_ids=[cats[0]["category_id"]],
        db_path=env["db_path"],
    )
    listed2 = proposals.list_proposals(
        status="pending_review", grouped=True, db_path=env["db_path"]
    )
    card2 = next(item for item in listed2["cards"] if item["kind"] == "variant_group")
    assert card2["requires_edit"] is False

    result = organize_groups.decide_group(group_id, action="approve", db_path=env["db_path"])
    assert result["ok"] is True
    assert result["operation_id"]
