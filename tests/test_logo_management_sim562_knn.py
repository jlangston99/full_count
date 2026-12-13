"""FILE GUIDE
SIM-562 — k-nearest-neighbour folder vote over the labeled logo library.

Covers similarity-weighted voting, multi-folder SHA-256 membership,
incremental rebuild (reuse unchanged hashes), letter/text-special
exclusion, handcrafted fallback, and Organize neighbour thumbnails.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.logo_management import (
    classify,
    config,
    embed_index,
    folder_embed_index,
    proposal_generation,
    proposals,
    scanner,
    suggest_assist,
)
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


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
def knn_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "birds").mkdir(parents=True)
    (new_root / "cats").mkdir(parents=True)
    (new_root / "themes").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    (new_root / "!! LOCATION").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    birds_a = new_root / "birds" / "blue_circle_a.png"
    birds_b = new_root / "birds" / "blue_circle_b.png"
    cats_a = new_root / "cats" / "orange_square_a.png"
    cats_b = new_root / "cats" / "orange_square_b.png"
    shared = new_root / "birds" / "shared_mark.png"
    shared_copy = new_root / "themes" / "shared_mark.png"
    letter = new_root / "!A" / "letter_blue.png"
    location = new_root / "!! LOCATION" / "city_blue.png"
    query = tmp_path / "query_blue_circle.png"

    _write_mark(birds_a, color=(20, 90, 210, 255), shape="ellipse")
    _write_mark(birds_b, color=(30, 100, 200, 255), shape="ellipse", size=(76, 76))
    _write_mark(cats_a, color=(230, 120, 20, 255), shape="rect")
    _write_mark(cats_b, color=(220, 110, 30, 255), shape="rect", size=(68, 68))
    _write_mark(shared, color=(20, 90, 210, 255), shape="ellipse", size=(64, 64))
    shutil.copy2(shared, shared_copy)
    _write_mark(letter, color=(20, 90, 210, 255), shape="ellipse")
    _write_mark(location, color=(20, 90, 210, 255), shape="ellipse")
    _write_mark(query, color=(24, 94, 206, 255), shape="ellipse", size=(74, 74))

    db_path = data_dir / "logo_assets.sqlite3"
    index_path = data_dir / "embed_cache" / "folder_embed_index.sqlite"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(embed_index, "MODEL_DIR", data_dir / "models")
    monkeypatch.setattr(
        embed_index, "CLIP_MODEL_PATH", data_dir / "models" / "clip_vision_quantized.onnx"
    )
    monkeypatch.setattr(embed_index, "clip_available", lambda: False)
    monkeypatch.setattr(folder_embed_index, "INDEX_PATH", index_path)

    return {
        "db_path": db_path,
        "data_dir": data_dir,
        "thumbs": thumbs,
        "new_root": new_root,
        "index_path": index_path,
        "query": query,
        "birds_a": birds_a,
        "shared": shared,
        "shared_copy": shared_copy,
        "letter": letter,
        "location": location,
    }


def _build(env, **kwargs):
    index = folder_embed_index.FolderEmbedIndex(
        tags_root=env["new_root"],
        index_path=env["index_path"],
    )
    folders = index.build(download_clip=False, **kwargs)
    return index, folders


def test_knn_vote_prefers_nearest_folder(knn_env):
    env = knn_env
    index, folders = _build(env)
    assert folders >= 2
    assert index.is_ready()
    assert index.last_build_stats["embedded"] >= 4
    ranked = index.rank_detailed(env["query"], top_k=3)
    assert ranked
    assert ranked[0].folder == "birds"
    assert ranked[0].neighbours
    assert len(ranked[0].neighbours) <= 3
    names = [item.folder for item in ranked]
    assert "birds" in names
    # Letter / text-special folders stay out of the visual vote.
    assert "!A" not in names
    assert "!! LOCATION" not in names


def test_multi_folder_logo_votes_for_each_membership(knn_env):
    env = knn_env
    index, _folders = _build(env)
    shared_hash = folder_embed_index.sha256_file(env["shared"])
    logo = index.logos[shared_hash]
    assert set(logo.folders) == {"birds", "themes"}
    # Same bytes, one embedding.
    assert list(index.hashes).count(shared_hash) == 1

    ranked = index.rank_detailed(env["shared"], top_k=5, knn_k=5)
    voted = {item.folder for item in ranked}
    assert "birds" in voted
    assert "themes" in voted


def test_incremental_rebuild_embeds_only_new_or_changed(knn_env):
    env = knn_env
    index, _folders = _build(env)
    first = dict(index.last_build_stats)
    assert first["embedded"] >= 4

    index2, _ = _build(env, incremental=True)
    second = dict(index2.last_build_stats)
    assert second["embedded"] == 0
    assert second["skipped_unchanged"] == first["files_indexed"]
    assert second["reused"] >= first["unique_hashes"]

    added = env["new_root"] / "birds" / "blue_circle_c.png"
    _write_mark(added, color=(18, 88, 208, 255), shape="ellipse", size=(70, 70))
    index3, _ = _build(env, incremental=True)
    third = dict(index3.last_build_stats)
    assert third["embedded"] == 1
    assert third["files_indexed"] == first["files_indexed"] + 1

    _write_mark(env["birds_a"], color=(12, 40, 180, 255), shape="ellipse", size=(80, 80))
    index4, _ = _build(env, incremental=True)
    fourth = dict(index4.last_build_stats)
    assert fourth["embedded"] == 1
    assert fourth["skipped_unchanged"] == third["files_indexed"] - 1


def test_handcrafted_fallback_without_clip(knn_env):
    env = knn_env
    assert embed_index.clip_available() is False
    index, folders = _build(env)
    assert folders >= 2
    assert index.backend == "handcrafted"
    ranked = index.rank(env["query"], top_k=2)
    assert ranked
    assert ranked[0][0] == "birds"


def test_assist_and_api_expose_neighbour_thumbnails(client, knn_env, monkeypatch):
    env = knn_env
    index, _ = _build(env)
    result = suggest_assist.assist_for_image(
        env["query"],
        tags_root=env["new_root"],
        category_index={},
        index=index,
        config_assist=suggest_assist.SuggestConfig(llm_refine=False),
    )
    visual = [folder for folder in result.folders if folder.reason == "visual"]
    assert visual
    assert visual[0].folder == "birds"
    assert visual[0].neighbours
    neighbour = visual[0].neighbours[0]
    assert neighbour["content_hash"]
    assert neighbour["thumb_url"].startswith("/api/logo-management/library-thumb/")

    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr(
        "backend.logo_management.proposal_generation.config.DB_PATH", env["db_path"]
    )
    monkeypatch.setattr("backend.logo_management.proposals.config.DB_PATH", env["db_path"])
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", env["new_root"])

    generated = proposal_generation.run_proposal_generation(
        status="New",
        include_protected=False,
        visual_assist=True,
        llm_refine=False,
        db_path=env["db_path"],
    )
    assert generated["running"] is False

    listed = proposals.list_proposals(status="pending_review", db_path=env["db_path"])
    with_neighbours = []
    for item in listed["items"]:
        folders = (item.get("assist") or {}).get("folders") or []
        for folder in folders:
            if folder.get("neighbours"):
                with_neighbours.append(folder)
    assert with_neighbours
    sample = with_neighbours[0]["neighbours"][0]
    assert sample.get("content_hash")

    status = client.get("/api/logo-management/folder-index")
    assert status.status_code == 200
    body = status.json()
    assert body.get("index_kind") == "knn-v1"
    assert body.get("knn_k") == 15

    thumb = client.get(f"/api/logo-management/library-thumb/{sample['content_hash']}")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/png")

    rebuilt = client.post(
        "/api/logo-management/folder-index",
        json={"sync": True, "incremental": True, "download_clip": False},
    )
    assert rebuilt.status_code == 200
    rebuilt_body = rebuilt.json()
    assert rebuilt_body.get("ok") is True
    assert rebuilt_body.get("embedded") == 0


def test_evaluate_compares_legacy_centroid_and_knn(knn_env):
    env = knn_env
    index, _folders = _build(env)
    report = folder_embed_index.evaluate_past_decisions(
        db_path=env["db_path"],
        limit=20,
        tags_root=env["new_root"],
        index_path=env["index_path"],
    )
    assert report["index_loaded"] is True
    assert report["source"] == "labeled_library_leave_one_out"
    assert report["considered"] >= 4
    assert report["new"]["top1"] is not None
    assert report["old"]["top1"] is not None
    assert report["new"]["top1"] >= report["old"]["top1"]
    assert report["mean_suggest_seconds"] is not None
    assert report["mean_suggest_seconds"] < 1.0
    loaded = folder_embed_index.FolderEmbedIndex(
        tags_root=env["new_root"],
        index_path=env["index_path"],
    )
    assert loaded.load()
    assert loaded.last_eval.get("source") == "labeled_library_leave_one_out"
    # Leave-one-out must not treat a logo as its own neighbour.
    shared_hash = folder_embed_index.sha256_file(env["shared"])
    ranked = index.rank_detailed(
        env["shared"],
        exclude_hash=shared_hash,
        top_k=3,
        knn_k=5,
    )
    neighbour_hashes = {
        item["content_hash"]
        for folder in ranked
        for item in folder.neighbours
    }
    assert shared_hash not in neighbour_hashes


def test_reuse_cached_hashes_without_knn_meta(knn_env):
    env = knn_env
    index, _folders = _build(env)
    first_embedded = index.last_build_stats["embedded"]
    assert first_embedded >= 4
    conn = index._connect()
    try:
        conn.execute("DELETE FROM meta")
        conn.execute("DELETE FROM library_file")
        conn.commit()
        cached = conn.execute("SELECT COUNT(*) FROM hash_embed").fetchone()[0]
    finally:
        conn.close()
    assert cached >= 4
    rebuilt, _ = _build(env, incremental=True)
    stats = rebuilt.last_build_stats
    assert stats["embedded"] == 0
    assert stats["reused"] >= cached
