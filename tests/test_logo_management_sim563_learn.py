"""FILE GUIDE
SIM-563 — every Organize approve / edit / reject becomes a labeled example
immediately. Covers approve, edit, reject, rollback, rebuild, opaque names,
queue re-score, and replay accuracy rising as decisions accumulate.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from backend.logo_management import (
    apply,
    categories,
    classify,
    config,
    db,
    embed_index,
    folder_embed_index,
    learned_examples,
    operations,
    proposals,
    scanner,
    suggest_assist,
)


def _write_mark(path: Path, *, color, shape: str = "ellipse", size=(72, 72)):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    box = [10, 10, size[0] - 10, size[1] - 10]
    if shape == "rect":
        draw.rectangle(box, fill=color)
    else:
        draw.ellipse(box, fill=color)
    img.save(path)


@pytest.fixture
def learn_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "birds").mkdir(parents=True)
    (new_root / "cats").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    cats_a = new_root / "cats" / "orange_square_a.png"
    cats_b = new_root / "cats" / "orange_square_b.png"
    birds_a = new_root / "birds" / "blue_circle_a.png"
    birds_b = new_root / "birds" / "blue_circle_b.png"
    pending_a = new_root / "!A" / "IMG_0423.png"
    pending_b = new_root / "!A" / "a1b2c3d4e5.png"
    pending_c = new_root / "!A" / "IMG_0999.png"
    _write_mark(cats_a, color=(230, 120, 20, 255), shape="rect")
    _write_mark(cats_b, color=(220, 110, 30, 255), shape="rect", size=(68, 68))
    _write_mark(birds_a, color=(20, 90, 210, 255), shape="ellipse")
    _write_mark(birds_b, color=(30, 100, 200, 255), shape="ellipse", size=(76, 76))
    _write_mark(pending_a, color=(24, 94, 206, 255), shape="ellipse", size=(74, 74))
    _write_mark(pending_b, color=(22, 92, 208, 255), shape="ellipse", size=(70, 70))
    _write_mark(pending_c, color=(26, 96, 204, 255), shape="ellipse", size=(78, 78))

    db_path = data_dir / "logo_assets.sqlite3"
    index_path = data_dir / "embed_cache" / "folder_embed_index.sqlite"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    monkeypatch.setattr(embed_index, "MODEL_DIR", data_dir / "models")
    monkeypatch.setattr(
        embed_index, "CLIP_MODEL_PATH", data_dir / "models" / "clip_vision_quantized.onnx"
    )
    monkeypatch.setattr(embed_index, "clip_available", lambda: False)
    monkeypatch.setattr(folder_embed_index, "INDEX_PATH", index_path)

    scanner.run_scan(include_new_library=True, db_path=db_path)
    cats = {
        row["name"].lower(): row["category_id"]
        for row in categories.list_categories(db_path=db_path)["items"]
    }
    return {
        "db_path": db_path,
        "data_dir": data_dir,
        "new_root": new_root,
        "index_path": index_path,
        "cats": cats,
        "pending_a": pending_a,
        "pending_b": pending_b,
        "pending_c": pending_c,
        "birds_a": birds_a,
        "cats_a": cats_a,
    }


def _build(env, **kwargs):
    index = folder_embed_index.FolderEmbedIndex(
        tags_root=env["new_root"],
        index_path=env["index_path"],
    )
    index.build(download_clip=False, **kwargs)
    return index


def _asset(env, name: str) -> dict:
    conn = db.connect(env["db_path"])
    row = conn.execute(
        "SELECT * FROM assets WHERE current_filename = ?", (name,)
    ).fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def _queue(env, name: str, *, cats: list[str], folders: list[str] | None = None) -> dict:
    asset = _asset(env, name)
    assist = None
    if folders:
        assist = {
            "folders": [{"folder": folder, "score": 0.7, "reason": "visual"} for folder in folders]
        }
    return proposals.upsert_proposal(
        asset_id=asset["asset_id"],
        proposed_filename=name,
        proposed_category_ids=cats,
        source="manual",
        assist=assist,
        db_path=env["db_path"],
    )


def _top_folder(index, path: Path) -> str | None:
    ranked = index.rank_detailed(path, top_k=3)
    return ranked[0].folder if ranked else None


def _score_for(index, path: Path, folder: str) -> float:
    ranked = index.rank_detailed(path, top_k=8)
    for item in ranked:
        if item.folder == folder:
            return float(item.score)
    return 0.0


def test_history_filename_boost_is_retired(learn_env):
    env = learn_env
    adjust = suggest_assist.history_folder_adjustments(
        env["pending_a"], ["birds", "cats"], db_path=env["db_path"]
    )
    assert adjust == {}
    matches = suggest_assist.filename_folder_matches(
        env["new_root"] / "birds" / "andover_birds.png", ["birds", "cats"]
    )
    assert any(name == "birds" for name, _score, _overlap in matches)


def test_approve_teaches_near_identical_opaque_pending(learn_env):
    env = learn_env
    # Start with cats labeled only so the pending blue mark is not birds yet.
    shutil.rmtree(env["new_root"] / "birds")
    (env["new_root"] / "birds").mkdir()
    index = _build(env)
    assert index.is_ready()
    before = _top_folder(index, env["pending_b"])
    assert before == "cats"

    birds_id = env["cats"]["birds"]
    first = _queue(env, "IMG_0423.png", cats=[birds_id], folders=["birds"])
    second = _queue(env, "a1b2c3d4e5.png", cats=[birds_id], folders=["cats"])
    decided = proposals.decide_proposal(
        first["proposal_id"], action="approve", db_path=env["db_path"]
    )
    assert decided["ok"] is True
    examples = learned_examples.list_examples(db_path=env["db_path"])
    assert any(item["source"] == "approved" for item in examples)
    assert learned_examples.session_count(db_path=env["db_path"]) >= 1

    index.load()
    after = _top_folder(index, env["pending_b"])
    assert after == "birds"

    refreshed = proposals.get_proposal(second["proposal_id"], db_path=env["db_path"])
    assist_folders = [
        item.get("folder") for item in (refreshed.get("assist") or {}).get("folders") or []
    ]
    assert assist_folders and assist_folders[0] == "birds"
    listed = proposals.list_proposals(status="pending_review", db_path=env["db_path"])
    assert listed["learned_session_count"] >= 1


def test_edit_adds_labeled_example_immediately(learn_env):
    env = learn_env
    shutil.rmtree(env["new_root"] / "birds")
    (env["new_root"] / "birds").mkdir()
    index = _build(env)
    assert _top_folder(index, env["pending_c"]) == "cats"

    cats_id = env["cats"]["cats"]
    birds_id = env["cats"]["birds"]
    first = _queue(env, "IMG_0423.png", cats=[cats_id], folders=["cats"])
    _queue(env, "IMG_0999.png", cats=[cats_id], folders=["cats"])
    proposals.update_proposal(
        first["proposal_id"],
        proposed_category_ids=[birds_id],
        db_path=env["db_path"],
    )
    examples = learned_examples.list_examples(db_path=env["db_path"], source="edited")
    assert examples
    index.load()
    assert _top_folder(index, env["pending_c"]) == "birds"


def test_reject_lowers_similar_pending_folder(learn_env):
    env = learn_env
    index = _build(env)
    assert index.is_ready()
    before = _score_for(index, env["pending_b"], "birds")
    assert before > 0

    birds_id = env["cats"]["birds"]
    first = _queue(env, "IMG_0423.png", cats=[birds_id], folders=["birds"])
    second = _queue(env, "a1b2c3d4e5.png", cats=[birds_id], folders=["birds"])
    decided = proposals.decide_proposal(
        first["proposal_id"], action="reject", db_path=env["db_path"]
    )
    assert decided["ok"] is True
    assert learned_examples.list_examples(db_path=env["db_path"], source="rejected")

    index.load()
    after = _score_for(index, env["pending_b"], "birds")
    assert after < before

    refreshed = proposals.get_proposal(second["proposal_id"], db_path=env["db_path"])
    folders = (refreshed.get("assist") or {}).get("folders") or []
    birds_row = next((item for item in folders if item.get("folder") == "birds"), None)
    if birds_row is not None:
        assert float(birds_row.get("score") or 0) <= before


def test_rollback_removes_learned_examples(learn_env):
    env = learn_env
    _build(env)
    birds_id = env["cats"]["birds"]
    first = _queue(env, "IMG_0423.png", cats=[birds_id], folders=["birds"])
    proposals.decide_proposal(first["proposal_id"], action="approve", db_path=env["db_path"])
    assert learned_examples.list_examples(db_path=env["db_path"])

    applied = apply.run_apply_job(
        proposal_ids=[first["proposal_id"]],
        confirm_large=True,
        db_path=env["db_path"],
    )
    assert applied.get("ok") is True
    op_id = applied["operation_id"]
    attached = [
        item
        for item in learned_examples.list_examples(db_path=env["db_path"])
        if item.get("operation_id") == op_id
    ]
    assert attached

    rolled = operations.rollback_operation(op_id, db_path=env["db_path"])
    assert rolled["ok"] is True
    remaining = [
        item
        for item in learned_examples.list_examples(db_path=env["db_path"])
        if item.get("operation_id") == op_id
    ]
    assert remaining == []


def test_full_rebuild_keeps_learned_examples(learn_env):
    env = learn_env
    index = _build(env)
    birds_id = env["cats"]["birds"]
    first = _queue(env, "IMG_0423.png", cats=[birds_id], folders=["birds"])
    proposals.decide_proposal(first["proposal_id"], action="approve", db_path=env["db_path"])
    before = learned_examples.list_examples(db_path=env["db_path"])
    assert before

    index.build(download_clip=False, incremental=False, force_reembed=True)
    after = learned_examples.list_examples(db_path=env["db_path"])
    assert {item["example_id"] for item in after} == {item["example_id"] for item in before}
    index.load()
    hashes = set(index.hashes)
    assert any(item["content_hash"] in hashes for item in after)


def test_replay_accuracy_rises_as_decisions_accumulate(learn_env):
    env = learn_env
    shutil.rmtree(env["new_root"] / "birds")
    (env["new_root"] / "birds").mkdir()
    index = _build(env)
    pending = [env["pending_a"], env["pending_b"], env["pending_c"]]
    decisions = [
        {"path": path, "expected_folders": ["birds"], "folders": ["birds"]}
        for path in pending
    ]

    def score_fn(decision, step):
        if step > 0:
            prior = pending[step - 1]
            learned_examples.add_example(
                source="approved",
                content_hash=folder_embed_index.sha256_file(prior),
                folders=["birds"],
                source_path=prior,
                db_path=env["db_path"],
            )
            index.load()
        ranked = index.rank_detailed(decision["path"], top_k=3)
        return [{"folder": item.folder} for item in ranked]

    report = learned_examples.replay_accuracy(decisions, score_fn=score_fn)
    assert report["steps"] == 3
    assert report["curve"][-1]["accuracy"] > report["curve"][0]["accuracy"]
    assert report["rose"] is True
