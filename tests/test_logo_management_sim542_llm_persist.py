"""FILE GUIDE
SIM-542 — Optional LLM refine (feature flag default OFF) + suggestion persistence.

Covers: flag-off ignores refine requests; flag-on + key allows refine; accept/reject
persists in suggestion_decisions across regenerate; Settings toggle; no cloud hard dep.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.logo_management import (
    classify,
    config,
    db,
    proposal_generation,
    proposals,
    scanner,
    suggest_assist,
    suggestion_store,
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
    (new_root / "birds").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255), text: str | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGBA", (96, 96), color)
        if text:
            draw = ImageDraw.Draw(img)
            draw.text((12, 36), text, fill=(255, 255, 255, 255))
        img.save(path)

    opaque = new_root / "!A" / "img_9999.png"
    birds = new_root / "birds" / "blue_heron_logo.png"
    _write_png(opaque, (200, 40, 40, 255), text="A")
    _write_png(birds, (40, 120, 200, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(config, "LLM_REFINE_ENABLED", False)
    monkeypatch.setattr(config, "LLM_API_KEY", "")

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "opaque": opaque,
        "birds": birds,
        "data_dir": data_dir,
        "thumbs": thumbs,
    }


def _scan(env, monkeypatch):
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_llm_refine_flag_off_ignores_request(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    called = {"n": 0}

    def _fake_refine(*args, **kwargs):
        called["n"] += 1
        return [
            suggest_assist.FolderSuggestion("birds", 0.9, reason="llm", precheck=True)
        ]

    monkeypatch.setattr(suggest_assist, "refine_with_llm", _fake_refine)
    monkeypatch.setattr(
        suggest_assist, "read_image_text", lambda path: ("", [], "none", ["no_tesseract"])
    )
    monkeypatch.setattr(config, "LLM_REFINE_ENABLED", False)
    monkeypatch.setattr("backend.logo_management.clip_text.local_refine_available", lambda: True)

    # Even if caller asks for refine, resolve_llm_refine must stay false when flag off.
    assert suggestion_store.resolve_llm_refine(True, db_path=env["db_path"]) is False

    suggest_assist.assist_for_image(
        env["birds"],
        tags_root=env["new_root"],
        category_index={},
        config_assist=suggest_assist.SuggestConfig(llm_refine=False),
    )
    assert called["n"] == 0


def test_llm_refine_runs_when_flag_on_and_local_clip(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    called = {"n": 0}

    def _fake_refine(*args, **kwargs):
        called["n"] += 1
        return [
            suggest_assist.FolderSuggestion("birds", 0.91, reason="clip-local", precheck=True)
        ]

    monkeypatch.setattr(suggest_assist, "refine_with_llm", _fake_refine)
    monkeypatch.setattr(
        suggest_assist, "read_image_text", lambda path: ("", [], "none", ["no_tesseract"])
    )
    monkeypatch.setattr(config, "LLM_REFINE_ENABLED", True)
    monkeypatch.setattr("backend.logo_management.clip_text.runtime_available", lambda: True)
    monkeypatch.setattr("backend.logo_management.clip_text.local_refine_available", lambda: True)

    assert suggestion_store.resolve_llm_refine(True, db_path=env["db_path"]) is True

    # Force low confidence so assist path attempts refine.
    monkeypatch.setattr(suggest_assist, "_is_low_confidence", lambda folders: True)

    result = suggest_assist.assist_for_image(
        env["birds"],
        tags_root=env["new_root"],
        category_index={},
        config_assist=suggest_assist.SuggestConfig(llm_refine=True),
    )
    assert called["n"] == 1
    assert result.llm_used is True


def test_suggestion_decision_persists_across_sessions(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    conn = db.connect(env["db_path"])
    asset = conn.execute(
        "SELECT asset_id, content_hash, current_filename, current_path FROM assets LIMIT 1"
    ).fetchone()
    conn.close()
    assert asset is not None

    suggestion_store.put(
        filename=asset["current_filename"],
        status=suggestion_store.STATUS_PENDING,
        asset_id=asset["asset_id"],
        content_hash=asset["content_hash"],
        suggested_name="Blue_Heron",
        folders=[{"folder": "birds", "score": 0.8, "reason": "visual"}],
        db_path=env["db_path"],
    )

    proposal = proposals.upsert_proposal(
        asset_id=asset["asset_id"],
        proposed_filename="Blue_Heron.png",
        proposed_category_ids=[],
        source="visual",
        confidence=0.8,
        uncertain=False,
        rationale="test",
        assist={
            "suggested_name": "Blue_Heron",
            "folders": [{"folder": "birds", "score": 0.8, "reason": "visual"}],
            "low_confidence": False,
            "llm_used": False,
        },
        db_path=env["db_path"],
    )

    decided = proposals.decide_proposal(
        proposal["proposal_id"],
        action="reject",
        db_path=env["db_path"],
    )
    assert decided["ok"] is True

    stored = suggestion_store.get(
        content_hash=asset["content_hash"],
        asset_id=asset["asset_id"],
        db_path=env["db_path"],
    )
    assert stored is not None
    assert stored["status"] == suggestion_store.STATUS_REJECTED

    # Fresh connection / "new session" still sees the decision.
    again = suggestion_store.get(
        content_hash=asset["content_hash"], db_path=env["db_path"]
    )
    assert again["status"] == "rejected"
    assert suggestion_store.should_skip_regenerate(
        content_hash=asset["content_hash"], db_path=env["db_path"]
    )


def test_generation_skips_persisted_rejects(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    conn = db.connect(env["db_path"])
    assets = conn.execute(
        "SELECT asset_id, content_hash, current_filename FROM assets"
    ).fetchall()
    conn.close()
    assert assets

    target = dict(assets[0])
    suggestion_store.mark_decision(
        status=suggestion_store.STATUS_REJECTED,
        content_hash=target["content_hash"],
        asset_id=target["asset_id"],
        filename=target["current_filename"],
        db_path=env["db_path"],
    )

    # Delete proposal row so only suggestion_decisions would block regenerate.
    conn = db.connect(env["db_path"])
    conn.execute("DELETE FROM proposals")
    conn.commit()
    conn.close()

    result = proposal_generation.run_proposal_generation(
        status="New",
        include_protected=False,
        visual_assist=False,
        llm_refine=False,
        db_path=env["db_path"],
    )
    assert result["running"] is False
    assert result["proposals_skipped"] >= 1


def test_settings_llm_refine_flag_roundtrip(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "LLM_REFINE_ENABLED", False)
    monkeypatch.setattr("backend.logo_management.clip_text.runtime_available", lambda: True)
    monkeypatch.setattr("backend.logo_management.clip_text.local_refine_available", lambda: True)

    before = suggestion_store.llm_refine_settings(db_path=env["db_path"])
    assert before["llm_refine_enabled"] is False
    assert before["llm_refine_available"] is False

    after = suggestion_store.set_llm_refine_enabled(True, db_path=env["db_path"])
    assert after["llm_refine_enabled"] is True
    assert after["llm_local_ready"] is True
    assert after["llm_refine_available"] is True
    assert after["llm_backend"] == "clip-local"

    # Flag on without the local runtime → not available. No cloud key is required.
    monkeypatch.setattr("backend.logo_management.clip_text.runtime_available", lambda: False)
    monkeypatch.setattr("backend.logo_management.clip_text.local_refine_available", lambda: False)
    no_runtime = suggestion_store.llm_refine_settings(db_path=env["db_path"])
    assert no_runtime["llm_refine_enabled"] is True
    assert no_runtime["llm_refine_available"] is False


def test_api_overview_exposes_llm_flags(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr(config, "LLM_REFINE_ENABLED", False)
    monkeypatch.setattr(config, "LLM_API_KEY", "")

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    body = overview.json()
    assist = body["organize_assist"]
    assert assist.get("llm_refine_default") is False
    assert assist.get("llm_refine_enabled") is False
    assert assist.get("llm_refine_available") is False

    llm = client.get("/api/logo-management/llm-refine")
    assert llm.status_code == 200
    assert llm.json().get("llm_refine_default") is False


def test_refine_with_llm_uses_local_clip_not_cloud(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(
        "backend.logo_management.clip_text.score_folders_for_image",
        lambda path, folders: [("birds", 0.88), ("mammals", 0.41)],
    )
    out = suggest_assist.refine_with_llm(
        env["birds"],
        [suggest_assist.FolderSuggestion("birds", 0.4)],
        ["birds", "mammals"],
        suggest_assist.SuggestConfig(llm_refine=True),
    )
    assert out is not None
    assert out[0].folder == "birds"
    assert out[0].reason == "clip-local"


def test_refine_with_llm_noop_when_flag_path_disabled(logo_mgmt_env):
    env = logo_mgmt_env
    out = suggest_assist.refine_with_llm(
        env["birds"],
        [suggest_assist.FolderSuggestion("birds", 0.4)],
        ["birds"],
        suggest_assist.SuggestConfig(llm_refine=False),
    )
    assert out is None


def test_filename_knights_prefers_knights_tag_over_clip_guesses(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    knights_file = env["new_root"] / "!! LOCATION NICKNAME" / "andover_knights.png"
    knights_file.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (96, 96), (30, 30, 90, 255)).save(knights_file)
    (env["new_root"] / "man knights").mkdir(parents=True, exist_ok=True)
    (env["new_root"] / "angel").mkdir(parents=True, exist_ok=True)
    (env["new_root"] / "devil").mkdir(parents=True, exist_ok=True)
    (env["new_root"] / "anchor").mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        "backend.logo_management.clip_text.score_folders_for_image",
        lambda path, folders: [
            ("angel", 0.91),
            ("devil", 0.88),
            ("anchor", 0.86),
            ("man knights", 0.41),
        ],
    )

    out = suggest_assist.refine_with_llm(
        knights_file,
        [suggest_assist.FolderSuggestion("angel", 0.4)],
        ["angel", "devil", "anchor", "man knights"],
        suggest_assist.SuggestConfig(llm_refine=True),
        db_path=env["db_path"],
    )
    assert out is not None
    names = [row.folder for row in out]
    assert "man knights" in names
    assert names[0] == "man knights"
    assert names.index("man knights") < names.index("angel")


def test_prior_knights_accept_boosts_later_knights_filename(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    suggestion_store.mark_decision(
        status=suggestion_store.STATUS_APPROVED,
        content_hash="knights-prior",
        asset_id="asset-prior-knights",
        filename="andover_knights.png",
        applied_folders=["man knights"],
        folders=[{"folder": "man knights", "score": 0.9, "reason": "filename"}],
        db_path=env["db_path"],
    )
    later = env["new_root"] / "!A" / "westford_knights.png"
    Image.new("RGBA", (96, 96), (10, 40, 80, 255)).save(later)
    (env["new_root"] / "man knights").mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        "backend.logo_management.clip_text.score_folders_for_image",
        lambda path, folders: [("angel", 0.9), ("man knights", 0.4)],
    )

    without_history = suggest_assist.history_folder_adjustments(
        later, ["angel", "man knights"], db_path=env["db_path"]
    )
    assert without_history.get("man knights", 0) == 0

    out = suggest_assist.refine_with_llm(
        later,
        [suggest_assist.FolderSuggestion("angel", 0.4)],
        ["angel", "man knights"],
        suggest_assist.SuggestConfig(llm_refine=True),
        db_path=env["db_path"],
    )
    assert out is not None
    assert out[0].folder == "man knights"
    assert out[0].score >= suggest_assist.FILENAME_MATCH_SCORE
